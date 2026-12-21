"""CS2 / HLTV 精细化 SQLite 关联数据库与同步脚本 (data/cs2_intel.db).

用法示例:
    python scripts/cs2_db.py sync-all          # 初始化 + 拉取近 3 个月排名/赛事/赛果/TYLOO VRS/Polymarket 快照
    python scripts/cs2_db.py sync-ranking      # 仅同步当前 + 近 3 个月月度排名快照
    python scripts/cs2_db.py sync-results --limit 100
    python scripts/cs2_db.py sync-markets      # 抓取 Polymarket CS2 实时盘口快照
    python scripts/cs2_db.py stats             # 查看库内统计与爆冷基准
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib
import re
import shutil
import sqlite3
import subprocess
import sys
import time
from typing import Any

import httpx

ROOT_DIR = pathlib.Path(__file__).resolve().parent.parent
DB_PATH = ROOT_DIR / "data" / "cs2_intel.db"
HLTV_PY = pathlib.Path(__file__).resolve().parent / "hltv.py"
GAMMA_BASE = "https://gamma-api.polymarket.com"
CLOB_BASE = "https://clob.polymarket.com"

SCHEMA_SQL = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS teams (
    team_id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    country TEXT,
    vrs_rank INTEGER,
    vrs_region_rank TEXT,
    hltv_rank INTEGER,
    hltv_points INTEGER,
    weeks_in_top30 INTEGER,
    avg_age REAL,
    coach TEXT,
    source_url TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS team_rankings_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    team_id INTEGER NOT NULL,
    snapshot_date TEXT NOT NULL,
    source TEXT NOT NULL,
    rank INTEGER NOT NULL,
    points INTEGER,
    rank_change INTEGER,
    UNIQUE(team_id, snapshot_date, source),
    FOREIGN KEY (team_id) REFERENCES teams(team_id)
);

CREATE TABLE IF NOT EXISTS players (
    player_id INTEGER PRIMARY KEY,
    nickname TEXT NOT NULL,
    real_name TEXT,
    country TEXT,
    team_id INTEGER,
    role TEXT,
    status TEXT DEFAULT 'active',
    age INTEGER,
    source_url TEXT,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (team_id) REFERENCES teams(team_id)
);

CREATE TABLE IF NOT EXISTS events (
    event_id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    tier TEXT,
    weight REAL,
    prize_pool_usd INTEGER,
    top10_team_count INTEGER,
    start_date TEXT,
    end_date TEXT,
    is_lan INTEGER,
    status TEXT,
    source_url TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS matches (
    match_id INTEGER PRIMARY KEY,
    event_id INTEGER,
    event_name TEXT,
    played_at TEXT,
    stage TEXT,
    is_arena INTEGER DEFAULT 0,
    format TEXT,
    is_lan INTEGER,
    team1_id INTEGER,
    team1_name TEXT,
    team2_id INTEGER,
    team2_name TEXT,
    team1_vrs_pre INTEGER,
    team2_vrs_pre INTEGER,
    team1_hltv_pre INTEGER,
    team2_hltv_pre INTEGER,
    score1 INTEGER,
    score2 INTEGER,
    winner_id INTEGER,
    winner_name TEXT,
    has_standin INTEGER DEFAULT 0,
    is_upset INTEGER,
    source_url TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS match_maps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    match_id INTEGER NOT NULL,
    mapstats_id INTEGER,
    map_order INTEGER,
    map_name TEXT,
    picked_by_team_id INTEGER,
    team1_rounds INTEGER,
    team2_rounds INTEGER,
    team1_t_rounds INTEGER,
    team1_ct_rounds INTEGER,
    overtime_count INTEGER DEFAULT 0,
    winner_id INTEGER,
    UNIQUE(match_id, map_order),
    FOREIGN KEY (match_id) REFERENCES matches(match_id)
);

CREATE TABLE IF NOT EXISTS team_map_pool (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    team_id INTEGER NOT NULL,
    map_name TEXT NOT NULL,
    window_days INTEGER NOT NULL DEFAULT 90,
    played INTEGER,
    win_rate REAL,
    pick_rate REAL,
    ban_rate REAL,
    round_win_rate REAL,
    t_round_win_rate REAL,
    ct_round_win_rate REAL,
    updated_at TEXT NOT NULL,
    UNIQUE(team_id, map_name, window_days),
    FOREIGN KEY (team_id) REFERENCES teams(team_id)
);

CREATE TABLE IF NOT EXISTS player_map_stats (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    match_id INTEGER NOT NULL,
    map_name TEXT NOT NULL DEFAULT 'ALL',
    player_id INTEGER NOT NULL,
    team_id INTEGER,
    opponent_id INTEGER,
    opponent_vrs_tier TEXT,
    kills INTEGER,
    deaths INTEGER,
    assists INTEGER,
    adr REAL,
    kast REAL,
    rating REAL,
    round_swing REAL,
    dpr REAL,
    opening_kills INTEGER,
    opening_deaths INTEGER,
    multi_kills_2k_plus INTEGER,
    clutches_won INTEGER,
    t_rating REAL,
    ct_rating REAL,
    side_diff REAL,
    UNIQUE(match_id, map_name, player_id),
    FOREIGN KEY (match_id) REFERENCES matches(match_id)
);

CREATE TABLE IF NOT EXISTS player_awards_and_splits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    player_id INTEGER NOT NULL,
    window_days INTEGER NOT NULL DEFAULT 90,
    split_key TEXT NOT NULL,
    maps_played INTEGER,
    avg_rating REAL,
    avg_adr REAL,
    avg_kast REAL,
    pct_maps_gt_1_00 REAL,
    pct_maps_gt_1_15 REAL,
    mvp_count INTEGER DEFAULT 0,
    evp_count INTEGER DEFAULT 0,
    updated_at TEXT NOT NULL,
    UNIQUE(player_id, window_days, split_key)
);

CREATE TABLE IF NOT EXISTS market_snapshots (
    snapshot_id INTEGER PRIMARY KEY AUTOINCREMENT,
    market_id TEXT NOT NULL,
    event_slug TEXT NOT NULL,
    event_title TEXT,
    question TEXT,
    match_id INTEGER,
    captured_at TEXT NOT NULL,
    phase TEXT DEFAULT 'pre_match',
    outcome_name TEXT,
    best_bid REAL,
    best_ask REAL,
    spread REAL,
    volume_24h REAL,
    liquidity REAL,
    fee_type TEXT,
    final_resolved_price REAL
);

CREATE TABLE IF NOT EXISTS intel_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    entity_type TEXT NOT NULL,
    entity_id TEXT,
    category TEXT,
    source_tier INTEGER,
    published_at TEXT,
    headline TEXT NOT NULL,
    source_url TEXT UNIQUE
);

CREATE INDEX IF NOT EXISTS idx_matches_played ON matches(played_at, event_id);
CREATE INDEX IF NOT EXISTS idx_matches_teams ON matches(team1_id, team2_id);
CREATE INDEX IF NOT EXISTS idx_pms_player_tier ON player_map_stats(player_id, opponent_vrs_tier);
CREATE INDEX IF NOT EXISTS idx_pms_player_opp ON player_map_stats(player_id, opponent_id);
CREATE INDEX IF NOT EXISTS idx_mkt_slug_time ON market_snapshots(event_slug, captured_at);
CREATE INDEX IF NOT EXISTS idx_rank_hist_date ON team_rankings_history(snapshot_date, source);
"""


def now_utc() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def extract_id(url: str | None, pattern: str) -> int | None:
    if not url:
        return None
    m = re.search(pattern, url)
    return int(m.group(1)) if m else None


def open_db() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA_SQL)
    return conn


def run_hltv(args: list[str]) -> Any:
    if not HLTV_PY.exists():
        raise FileNotFoundError(f"找不到 hltv.py: {HLTV_PY}")
    res = subprocess.run(
        [sys.executable, str(HLTV_PY), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=90,
    )
    if res.returncode != 0:
        err = (res.stderr or res.stdout or "").strip()[:300]
        raise RuntimeError(f"hltv.py {' '.join(args)} failed (code {res.returncode}): {err}")
    return json.loads(res.stdout)


def _month_to_num(month_str: str | int) -> int:
    if isinstance(month_str, int):
        return month_str
    months = {
        "january": 1, "february": 2, "march": 3, "april": 4,
        "may": 5, "june": 6, "july": 7, "august": 8,
        "september": 9, "october": 10, "november": 11, "december": 12,
    }
    return months.get(str(month_str).lower(), 1)


def _nearest_monday(d: dt.date) -> dt.date:
    return d - dt.timedelta(days=d.weekday())


def sync_ranking(conn: sqlite3.Connection, dates: list[str | None] | None = None, limit: int = 100) -> int:
    if dates is None:
        today = dt.date.today()
        # HLTV 历史排名固定每周一发布: 当前 + 近 3 个月每月一张周一快照
        dates = [
            None,
            _nearest_monday(today - dt.timedelta(days=30)).isoformat(),
            _nearest_monday(today - dt.timedelta(days=60)).isoformat(),
            _nearest_monday(today - dt.timedelta(days=90)).isoformat(),
        ]
    total_rows = 0
    ts = now_utc()
    for d in dates:
        cmd = ["ranking", "--limit", str(limit)]
        if d:
            cmd += ["--date", d]
        try:
            data = run_hltv(cmd)
        except Exception as exc:
            print(f"  [ranking skip {d or 'current'}] {exc}")
            continue

        rd = data.get("ranking_date") or {}
        if rd.get("year") and rd.get("month") and rd.get("day"):
            snap_date = f"{rd['year']:04d}-{_month_to_num(rd['month']):02d}-{int(rd['day']):02d}"
        else:
            snap_date = d or dt.date.today().isoformat()

        teams = data.get("teams") or []
        is_current = d is None
        for t in teams:
            tid = extract_id(t.get("url"), r"/team/(\d+)/")
            if not tid:
                continue
            conn.execute(
                """
                INSERT INTO teams (team_id, name, hltv_rank, hltv_points, source_url, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(team_id) DO UPDATE SET
                    name = excluded.name,
                    hltv_rank = CASE WHEN ? THEN excluded.hltv_rank ELSE teams.hltv_rank END,
                    hltv_points = CASE WHEN ? THEN excluded.hltv_points ELSE teams.hltv_points END,
                    source_url = COALESCE(excluded.source_url, teams.source_url),
                    updated_at = excluded.updated_at
                """,
                (tid, t["team"], t.get("position"), t.get("points"), t.get("url"), ts, is_current, is_current),
            )
            conn.execute(
                """
                INSERT INTO team_rankings_history (team_id, snapshot_date, source, rank, points, rank_change)
                VALUES (?, ?, 'hltv', ?, ?, ?)
                ON CONFLICT(team_id, snapshot_date, source) DO UPDATE SET
                    rank = excluded.rank, points = excluded.points, rank_change = excluded.rank_change
                """,
                (tid, snap_date, t.get("position"), t.get("points"), t.get("change")),
            )
            if is_current:
                for p in t.get("roster") or []:
                    pid = extract_id(p.get("url"), r"/player/(\d+)/")
                    if not pid:
                        continue
                    conn.execute(
                        """
                        INSERT INTO players (player_id, nickname, team_id, source_url, updated_at)
                        VALUES (?, ?, ?, ?, ?)
                        ON CONFLICT(player_id) DO UPDATE SET
                            nickname = excluded.nickname,
                            team_id = excluded.team_id,
                            source_url = COALESCE(excluded.source_url, players.source_url),
                            updated_at = excluded.updated_at
                        """,
                        (pid, p["nickname"], tid, p.get("url"), ts),
                    )
            total_rows += 1
        conn.commit()
        print(f"  [ranking {snap_date}] 写入 {len(teams)} 支队伍")
        time.sleep(0.8)
    return total_rows


def sync_tyloo(conn: sqlite3.Connection) -> dict[str, Any]:
    data = run_hltv(["team", "TYLOO"])
    tid = data.get("team_id") or 4863
    vrs_rank, vrs_region, hltv_rank, weeks_top30, avg_age, coach = None, None, None, None, None, None
    for s in data.get("profile_stats") or []:
        lbl = (s.get("label") or "").lower()
        val = s.get("value") or ""
        if "valve ranking" in lbl:
            m = re.search(r"#(\d+)", val)
            if m:
                vrs_rank = int(m.group(1))
            mr = re.search(r"\(([^)]+)\)", val)
            if mr:
                vrs_region = mr.group(1).strip()
        elif "world ranking" in lbl:
            m = re.search(r"#(\d+)", val)
            if m:
                hltv_rank = int(m.group(1))
        elif "weeks in top30" in lbl:
            m = re.search(r"(\d+)", val)
            if m:
                weeks_top30 = int(m.group(1))
        elif "average player age" in lbl:
            m = re.search(r"(\d+(?:\.\d+)?)", val)
            if m:
                avg_age = float(m.group(1))
        elif "coach" in lbl:
            coach = val.strip()

    ts = now_utc()
    conn.execute(
        """
        INSERT INTO teams (team_id, name, country, vrs_rank, vrs_region_rank, hltv_rank, weeks_in_top30, avg_age, coach, source_url, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(team_id) DO UPDATE SET
            country = excluded.country,
            vrs_rank = excluded.vrs_rank,
            vrs_region_rank = excluded.vrs_region_rank,
            hltv_rank = excluded.hltv_rank,
            weeks_in_top30 = excluded.weeks_in_top30,
            avg_age = excluded.avg_age,
            coach = excluded.coach,
            source_url = excluded.source_url,
            updated_at = excluded.updated_at
        """,
        (tid, data.get("name", "TYLOO"), data.get("country"), vrs_rank, vrs_region, hltv_rank, weeks_top30, avg_age, coach, data.get("source_url"), ts),
    )
    if vrs_rank:
        conn.execute(
            """
            INSERT INTO team_rankings_history (team_id, snapshot_date, source, rank)
            VALUES (?, ?, 'vrs', ?)
            ON CONFLICT(team_id, snapshot_date, source) DO UPDATE SET rank = excluded.rank
            """,
            (tid, dt.date.today().isoformat(), vrs_rank),
        )
    for p in data.get("roster") or []:
        pid = extract_id(p.get("url"), r"/player/(\d+)/")
        if not pid:
            continue
        conn.execute(
            """
            INSERT INTO players (player_id, nickname, real_name, country, team_id, role, source_url, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(player_id) DO UPDATE SET
                nickname = excluded.nickname,
                real_name = excluded.real_name,
                country = excluded.country,
                team_id = excluded.team_id,
                role = COALESCE(excluded.role, players.role),
                source_url = excluded.source_url,
                updated_at = excluded.updated_at
            """,
            (pid, p.get("nickname"), p.get("real_name"), p.get("country"), tid, p.get("role"), p.get("url"), ts),
        )
    conn.commit()
    pool_size = (2 * vrs_rank - 1) if vrs_rank else 95
    print(f"  [TYLOO 基准线] VRS=#{vrs_rank} ({vrs_region}) | HLTV=#{hltv_rank} | 对称统计池目标=前 {pool_size} 支队")
    return {"vrs_rank": vrs_rank, "hltv_rank": hltv_rank, "pool_size": pool_size}


def sync_events(conn: sqlite3.Connection) -> int:
    ts = now_utc()
    count = 0
    for status in ("ongoing", "upcoming"):
        try:
            data = run_hltv(["events", "--status", status, "--limit", "30"])
        except Exception as exc:
            print(f"  [events skip {status}] {exc}")
            continue
        items = data.get("items") if isinstance(data, dict) else data
        if not isinstance(items, list):
            continue
        for ev in items:
            eid = ev.get("event_id") or extract_id(ev.get("url"), r"/events/(\d+)/")
            if not eid:
                continue
            loc = str(ev.get("location") or ev.get("prize_or_type") or "")
            is_lan = 0 if "online" in loc.lower() else 1
            prize_raw = str(ev.get("prize_or_type") or "")
            prize_num = int(re.sub(r"[^\d]", "", prize_raw)) if "$" in prize_raw and re.search(r"\d", prize_raw) else None
            conn.execute(
                """
                INSERT INTO events (event_id, name, tier, prize_pool_usd, start_date, end_date, is_lan, status, source_url, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(event_id) DO UPDATE SET
                    name = excluded.name,
                    prize_pool_usd = COALESCE(excluded.prize_pool_usd, events.prize_pool_usd),
                    status = excluded.status,
                    updated_at = excluded.updated_at
                """,
                (eid, ev.get("name") or "", ev.get("prize_or_type"), prize_num, ev.get("start_at"), ev.get("end_at"), is_lan, ev.get("status") or status, ev.get("url"), ts),
            )
            count += 1
        time.sleep(0.8)
    conn.commit()
    print(f"  [events] 写入/更新 {count} 个赛事")
    return count


def sync_results(conn: sqlite3.Connection, limit: int = 100) -> int:
    data = run_hltv(["results", "--limit", str(limit)])
    items = data.get("items") if isinstance(data, dict) else data
    if not isinstance(items, list):
        return 0

    rank_map = {
        r["name"].lower(): r["hltv_rank"]
        for r in conn.execute("SELECT name, hltv_rank FROM teams WHERE hltv_rank IS NOT NULL").fetchall()
    }
    ts = now_utc()
    count = 0
    for m in items:
        mid = m.get("match_id") or extract_id(m.get("url"), r"/matches/(\d+)/")
        if not mid:
            continue
        teams = m.get("teams") or []
        def _tname(x: Any) -> str:
            return (x.get("name") if isinstance(x, dict) else str(x or "")).strip()
        t1 = _tname(teams[0]) if len(teams) > 0 else ""
        t2 = _tname(teams[1]) if len(teams) > 1 else ""
        score = m.get("score") or {}
        s1 = score.get("home") if isinstance(score, dict) else None
        s2 = score.get("away") if isinstance(score, dict) else None
        winner = m.get("winner") or (t1 if (isinstance(s1, int) and isinstance(s2, int) and s1 > s2) else (t2 if (isinstance(s1, int) and isinstance(s2, int) and s2 > s1) else None))

        r1 = rank_map.get(t1.lower())
        r2 = rank_map.get(t2.lower())
        is_upset = None
        if winner and (r1 is not None or r2 is not None):
            eff1 = r1 if r1 is not None else 999
            eff2 = r2 if r2 is not None else 999
            if eff1 != eff2:
                fav = t1 if eff1 < eff2 else t2
                is_upset = 1 if winner != fav else 0

        conn.execute(
            """
            INSERT INTO matches (
                match_id, event_name, played_at, format, team1_name, team2_name,
                team1_hltv_pre, team2_hltv_pre, score1, score2, winner_name,
                is_upset, source_url, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(match_id) DO UPDATE SET
                score1 = excluded.score1,
                score2 = excluded.score2,
                winner_name = excluded.winner_name,
                is_upset = COALESCE(excluded.is_upset, matches.is_upset),
                updated_at = excluded.updated_at
            """,
            (
                mid,
                m.get("event"),
                m.get("played_at"),
                str(m.get("format_or_map") or "").upper() or None,
                t1, t2, r1, r2, s1, s2, winner, is_upset, m.get("url"), ts,
            ),
        )
        count += 1
    conn.commit()
    print(f"  [results] 写入/更新 {count} 场近期赛果")
    return count


def sync_markets(conn: sqlite3.Connection, limit: int = 25) -> int:
    ts = now_utc()
    count = 0
    with httpx.Client(timeout=15.0, follow_redirects=True) as client:
        r = client.get(
            f"{GAMMA_BASE}/events",
            params={
                "active": "true",
                "closed": "false",
                "tag_slug": "counter-strike-2",
                "limit": limit,
                "order": "volume24hr",
                "ascending": "false",
            },
        )
        r.raise_for_status()
        for e in r.json():
            slug = e.get("slug") or ""
            title = e.get("title") or ""
            vol = float(e.get("volume24hr") or 0)
            liq = float(e.get("liquidity") or 0)
            for m in e.get("markets") or []:
                mid = str(m.get("id") or "")
                tokens = json.loads(m["clobTokenIds"]) if isinstance(m.get("clobTokenIds"), str) else (m.get("clobTokenIds") or [])
                outcomes = json.loads(m["outcomes"]) if isinstance(m.get("outcomes"), str) else (m.get("outcomes") or [])
                if not tokens or not outcomes:
                    continue
                prices = json.loads(m["outcomePrices"]) if isinstance(m.get("outcomePrices"), str) else (m.get("outcomePrices") or [])
                for i, tok in enumerate(tokens[:2]):
                    outcome_name = outcomes[i] if i < len(outcomes) else f"O{i}"
                    bid = ask = None
                    try:
                        mid_p = float(prices[i]) if i < len(prices) else None
                    except Exception:
                        mid_p = None
                    # 仅对主成交量 >= $500 的盘口拉 CLOB 实时盘口，避免无谓请求
                    if vol >= 500:
                        try:
                            rb = client.get(f"{CLOB_BASE}/book", params={"token_id": str(tok)})
                            if rb.status_code == 200:
                                bk = rb.json()
                                if bk.get("bids"):
                                    bid = max(float(x["price"]) for x in bk["bids"])
                                if bk.get("asks"):
                                    ask = min(float(x["price"]) for x in bk["asks"])
                        except Exception:
                            pass
                    if bid is None and ask is None:
                        bid = ask = mid_p
                    spread = round(ask - bid, 4) if (bid is not None and ask is not None) else None
                    conn.execute(
                        """
                        INSERT INTO market_snapshots (
                            market_id, event_slug, event_title, question, captured_at,
                            outcome_name, best_bid, best_ask, spread, volume_24h, liquidity, fee_type
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (mid, slug, title, m.get("question"), ts, outcome_name, bid, ask, spread, vol, liq, m.get("feeType")),
                    )
                    count += 1
    conn.commit()
    print(f"  [markets] 写入 {count} 条 Polymarket CS2 盘口快照")
    return count


def sync_intel(conn: sqlite3.Connection, limit: int = 30) -> int:
    data = run_hltv(["news", "--limit", str(limit)])
    items = data.get("items") if isinstance(data, dict) else []
    count = 0
    for it in items:
        title = (it.get("title") or "").strip()
        url = (it.get("url") or "").strip()
        if not title or not url:
            continue
        low = title.lower()
        if any(k in low for k in ("bench", "benched", "leave", "depart", "release")):
            cat = "bench"
        elif any(k in low for k in ("sign", "join", "transfer", "roster", "rostermania", "move")):
            cat = "transfer"
        elif any(k in low for k in ("stand-in", "standin", "sub", "replace")):
            cat = "standin"
        elif any(k in low for k in ("retire", "retirement")):
            cat = "retirement"
        elif any(k in low for k in ("visa", "sick", "illness", "health", "miss")):
            cat = "absence"
        else:
            cat = "news"
        conn.execute(
            """
            INSERT INTO intel_events (entity_type, entity_id, category, source_tier, published_at, headline, source_url)
            VALUES ('news', ?, ?, 1, ?, ?, ?)
            ON CONFLICT(source_url) DO NOTHING
            """,
            (str(it.get("news_id") or ""), cat, it.get("published_at"), title, url),
        )
        count += 1
    conn.commit()
    print(f"  [intel] 写入/跳过 {count} 条 HLTV 最新新闻情报")
    return count


def sync_map_pool(conn: sqlite3.Connection, team_ids: list[int] | None = None, top_n: int = 5) -> int:
    """通过 OpenCLI (真实 Chrome) 抓战队地图池写入 team_map_pool."""
    if team_ids:
        placeholders = ",".join("?" for _ in team_ids)
        rows = conn.execute(
            f"SELECT team_id, name, source_url FROM teams WHERE team_id IN ({placeholders})",
            team_ids,
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT team_id, name, source_url FROM teams WHERE hltv_rank IS NOT NULL ORDER BY hltv_rank LIMIT ?",
            (top_n,),
        ).fetchall()

    ts = now_utc()
    inserted = 0
    for r in rows:
        tid = r["team_id"]
        slug = re.sub(r"[^a-z0-9]+", "-", (r["name"] or "").lower()).strip("-")
        if r["source_url"]:
            m = re.search(r"/team/\d+/([^/?#]+)", r["source_url"])
            if m:
                slug = m.group(1)
        ref = f"{tid}/{slug}"
        print(f"  [map-pool] 拉取 {r['name']} ({ref})...")
        opencli_bin = shutil.which("opencli") or "opencli"
        try:
            res = subprocess.run(
                [opencli_bin, "hltv", "team-map-pool", ref, "-f", "json"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=90,
            )
            if res.returncode != 0:
                print(f"    跳过: {(res.stderr or res.stdout)[:160]}")
                continue
            payload = json.loads(res.stdout)
            if not payload.get("ok"):
                print(f"    跳过: {payload.get('error')}")
                continue
            data = payload.get("data") or []
        except Exception as exc:
            print(f"    跳过: {exc}")
            continue

        cnt = 0
        for it in data:
            if it.get("category") != "map":
                continue
            map_name = it.get("key")
            if not map_name:
                continue
            det = it.get("details") or {}
            wr = it.get("winRatePct")
            pr = det.get("pickPct")
            br = det.get("banPct")
            conn.execute(
                """
                INSERT INTO team_map_pool (
                    team_id, map_name, window_days, played, win_rate, pick_rate, ban_rate, updated_at
                ) VALUES (?, ?, 90, ?, ?, ?, ?, ?)
                ON CONFLICT(team_id, map_name, window_days) DO UPDATE SET
                    played = COALESCE(excluded.played, team_map_pool.played),
                    win_rate = excluded.win_rate,
                    pick_rate = COALESCE(excluded.pick_rate, team_map_pool.pick_rate),
                    ban_rate = COALESCE(excluded.ban_rate, team_map_pool.ban_rate),
                    updated_at = excluded.updated_at
                """,
                (
                    tid,
                    map_name,
                    it.get("maps"),
                    round(wr / 100.0, 4) if wr is not None else None,
                    round(pr / 100.0, 4) if pr is not None else None,
                    round(br / 100.0, 4) if br is not None else None,
                    ts,
                ),
            )
            cnt += 1
        conn.commit()
        inserted += cnt
        print(f"    写入 {cnt} 张地图")
    return inserted


def sync_player_stats(conn: sqlite3.Connection, months: int = 3, min_maps: int = 5, max_pages: int = 8) -> int:
    """使用 hltv.py stats (Player Explorer) 批量同步近 3 个月选手 Rating 3.0 / 地图数 / 状态 / 战队 / FACEIT ELO."""
    ts = now_utc()
    total = 0
    for level in ("top30", "outside30"):
        offset = 0
        pages_done = 0
        while pages_done < max_pages:
            try:
                data = run_hltv([
                    "stats", "--months", str(months), "--status", "active",
                    "--team-level", level, "--min-maps", str(min_maps),
                    "--limit", "100", "--offset", str(offset),
                ])
            except Exception as exc:
                print(f"  [player-stats {level} offset={offset}] 跳过: {exc}")
                break
            players = data.get("players") or []
            if not players:
                break
            for p in players:
                pid = p.get("player_id")
                if not pid:
                    continue
                tname = p.get("team")
                tid = None
                if tname:
                    row = conn.execute("SELECT team_id FROM teams WHERE LOWER(name)=LOWER(?)", (tname,)).fetchone()
                    if row:
                        tid = row["team_id"]
                conn.execute(
                    """
                    INSERT INTO players (player_id, nickname, real_name, country, team_id, status, age, source_url, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(player_id) DO UPDATE SET
                        nickname = excluded.nickname,
                        real_name = COALESCE(excluded.real_name, players.real_name),
                        country = COALESCE(excluded.country, players.country),
                        team_id = COALESCE(excluded.team_id, players.team_id),
                        status = COALESCE(excluded.status, players.status),
                        age = COALESCE(excluded.age, players.age),
                        updated_at = excluded.updated_at
                    """,
                    (
                        pid,
                        p.get("nickname") or "",
                        p.get("real_name"),
                        p.get("country"),
                        tid,
                        (p.get("status") or "active").lower(),
                        p.get("age"),
                        p.get("details_url"),
                        ts,
                    ),
                )
                split_key = f"all_{level}"
                conn.execute(
                    """
                    INSERT INTO player_awards_and_splits (
                        player_id, window_days, split_key, maps_played, avg_rating, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(player_id, window_days, split_key) DO UPDATE SET
                        maps_played = excluded.maps_played,
                        avg_rating = excluded.avg_rating,
                        updated_at = excluded.updated_at
                    """,
                    (pid, months * 30, split_key, p.get("maps_played"), p.get("rating_3_0"), ts),
                )
                total += 1
            conn.commit()
            pag = data.get("pagination") or {}
            print(f"  [player-stats {level} offset={offset}] 写入 {len(players)} 人 (total_matching={pag.get('total_matching')})")
            pages_done += 1
            if not pag.get("has_more") or pag.get("next_offset") is None:
                break
            # limit=100 一次翻 4 页(4*25)
            offset = offset + 100
            time.sleep(0.8)
    print(f"  [player-stats] 共写入/更新 {total} 条近 {months} 个月选手 Rating 3.0 记录")
    return total


def _parse_float(val: Any) -> float | None:
    if val is None:
        return None
    s = str(val).replace("%", "").replace("+", "").strip()
    try:
        return float(s)
    except ValueError:
        return None


def _rank_tier(rank: int | None) -> str:
    if rank is None:
        return "other"
    if rank <= 5:
        return "top5"
    if rank <= 10:
        return "top10"
    if rank <= 20:
        return "top20"
    if rank <= 30:
        return "top30"
    if rank <= 50:
        return "top50"
    if rank <= 100:
        return "top100"
    return "other"


def sync_match_details(conn: sqlite3.Connection, limit: int = 25) -> int:
    """用 hltv.py match 回填 match_maps 与 player_map_stats (含 kills/deaths/adr/kast/rating/round_swing)."""
    rows = conn.execute(
        """
        SELECT m.match_id, m.source_url, m.team1_name, m.team2_name
        FROM matches m
        WHERE m.source_url IS NOT NULL
          AND NOT EXISTS (SELECT 1 FROM match_maps mm WHERE mm.match_id = m.match_id)
        ORDER BY COALESCE(m.team1_hltv_pre, 999) + COALESCE(m.team2_hltv_pre, 999), m.played_at DESC
        LIMIT ?
        """,
        (limit,),
    ).fetchall()

    team_lookup = {
        r["name"].lower(): (r["team_id"], r["hltv_rank"])
        for r in conn.execute("SELECT team_id, name, hltv_rank FROM teams").fetchall()
    }
    ts = now_utc()
    done = 0
    maps_written = 0
    pstats_written = 0

    for r in rows:
        mid = r["match_id"]
        url = r["source_url"]
        try:
            data = run_hltv(["match", url])
        except Exception as exc:
            print(f"  [match skip {mid}] {str(exc)[:140]}")
            continue

        # 补全 matches 的 event_id / team1_id / team2_id / is_lan / format
        ev_id = data.get("event_id")
        mt_teams = data.get("teams") or []
        t1_id = mt_teams[0].get("team_id") if len(mt_teams) > 0 else None
        t2_id = mt_teams[1].get("team_id") if len(mt_teams) > 1 else None
        t1_name = mt_teams[0].get("name") if len(mt_teams) > 0 else r["team1_name"]
        t2_name = mt_teams[1].get("name") if len(mt_teams) > 1 else r["team2_name"]
        for idx_t, mt in enumerate(mt_teams[:2]):
            mt_tid = mt.get("team_id")
            if mt_tid and mt.get("name"):
                conn.execute(
                    "INSERT OR IGNORE INTO teams (team_id, name, updated_at) VALUES (?, ?, ?)",
                    (mt_tid, mt.get("name"), ts),
                )
        if ev_id or t1_id or t2_id:
            conn.execute(
                """
                UPDATE matches SET
                    event_id = COALESCE(?, event_id),
                    team1_id = COALESCE(?, team1_id),
                    team2_id = COALESCE(?, team2_id),
                    updated_at = ?
                WHERE match_id = ?
                """,
                (ev_id, t1_id, t2_id, ts, mid),
            )
        # 写入 match_maps
        for idx, mp in enumerate(data.get("maps") or [], 1):
            m_teams = mp.get("teams") or []
            s1 = m_teams[0].get("score") if len(m_teams) > 0 else None
            s2 = m_teams[1].get("score") if len(m_teams) > 1 else None
            w_id = None
            if isinstance(s1, int) and isinstance(s2, int):
                w_id = t1_id if s1 > s2 else (t2_id if s2 > s1 else None)
            mapstats_id = extract_id(mp.get("stats_url"), r"/mapstatsid/(\d+)/")
            ot = 0
            if isinstance(s1, int) and isinstance(s2, int) and max(s1, s2) > 13:
                ot = max(1, (max(s1, s2) - 13 + 2) // 3)
            conn.execute(
                """
                INSERT INTO match_maps (
                    match_id, mapstats_id, map_order, map_name, team1_rounds, team2_rounds, overtime_count, winner_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(match_id, map_order) DO UPDATE SET
                    mapstats_id = COALESCE(excluded.mapstats_id, match_maps.mapstats_id),
                    team1_rounds = excluded.team1_rounds,
                    team2_rounds = excluded.team2_rounds,
                    overtime_count = excluded.overtime_count,
                    winner_id = excluded.winner_id
                """,
                (mid, mapstats_id, idx, mp.get("map"), s1, s2, ot, w_id),
            )
            maps_written += 1

        # 写入 player_map_stats (All maps / Both sides)
        ps_groups = data.get("player_stats") or []
        for g in ps_groups:
            g_team = (g.get("team") or "").strip()
            g_info = team_lookup.get(g_team.lower())
            g_tid = g_info[0] if g_info else (t1_id if g_team.lower() == (t1_name or "").lower() else t2_id)
            opp_name = (t2_name if g_team.lower() == (t1_name or "").lower() else t1_name) or ""
            opp_info = team_lookup.get(opp_name.lower())
            opp_id = opp_info[0] if opp_info else (t2_id if g_tid == t1_id else t1_id)
            opp_tier = _rank_tier(opp_info[1] if opp_info else None)

            for pl in g.get("players") or []:
                pid = pl.get("player_id")
                if not pid:
                    continue
                kd = str(pl.get("kd") or "")
                k = d = None
                if "-" in kd:
                    parts = kd.split("-", 1)
                    try:
                        k, d = int(parts[0].strip()), int(parts[1].strip())
                    except ValueError:
                        pass
                conn.execute(
                    """
                    INSERT INTO players (player_id, nickname, country, team_id, source_url, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(player_id) DO UPDATE SET
                        nickname = excluded.nickname,
                        country = COALESCE(excluded.country, players.country),
                        updated_at = excluded.updated_at
                    """,
                    (pid, pl.get("nickname") or "", pl.get("country"), g_tid, pl.get("url"), ts),
                )
                conn.execute(
                    """
                    INSERT INTO player_map_stats (
                        match_id, map_name, player_id, team_id, opponent_id, opponent_vrs_tier,
                        kills, deaths, adr, kast, rating, round_swing
                    ) VALUES (?, 'ALL', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(match_id, map_name, player_id) DO UPDATE SET
                        kills = excluded.kills,
                        deaths = excluded.deaths,
                        adr = excluded.adr,
                        kast = excluded.kast,
                        rating = excluded.rating,
                        round_swing = excluded.round_swing
                    """,
                    (
                        mid, pid, g_tid, opp_id, opp_tier,
                        k, d, _parse_float(pl.get("adr")), _parse_float(pl.get("kast")),
                        _parse_float(pl.get("rating")), _parse_float(pl.get("round_swing")),
                    ),
                )
                pstats_written += 1
        conn.commit()
        done += 1
        print(f"  [match {done}/{len(rows)}] #{mid} {t1_name} vs {t2_name} -> maps={len(data.get('maps') or [])}")
        time.sleep(0.8)
    print(f"  [match-details] 完成 {done} 场: 新增 {maps_written} 张图, {pstats_written} 条选手对位数据")
    return done


def print_stats(conn: sqlite3.Connection) -> None:
    print(f"\n=== 数据库概览: {DB_PATH} ({DB_PATH.stat().st_size / 1024:.1f} KB) ===")
    for tbl in ("teams", "team_rankings_history", "players", "events", "matches", "match_maps", "team_map_pool", "player_map_stats", "player_awards_and_splits", "market_snapshots", "intel_events"):
        n = conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0]
        print(f"  {tbl:<26} {n:>6} 行")

    dates = [r[0] for r in conn.execute("SELECT DISTINCT snapshot_date FROM team_rankings_history WHERE source='hltv' ORDER BY snapshot_date").fetchall()]
    print(f"\nHLTV 排名快照日期 ({len(dates)} 期): {', '.join(dates) if dates else '无'}")

    tyloo = conn.execute("SELECT name, vrs_rank, vrs_region_rank, hltv_rank, coach FROM teams WHERE team_id=4863").fetchone()
    if tyloo:
        print(f"基准线 TYLOO: VRS=#{tyloo['vrs_rank']} ({tyloo['vrs_region_rank']}) | HLTV=#{tyloo['hltv_rank']} | 教练={tyloo['coach']}")

    upsets = conn.execute("SELECT COUNT(*), SUM(CASE WHEN is_upset=1 THEN 1 ELSE 0 END) FROM matches WHERE is_upset IS NOT NULL").fetchone()
    if upsets and upsets[0]:
        u_total, u_cnt = upsets[0], upsets[1] or 0
        print(f"\n赛果爆冷初筛 (基于当前 HLTV Top30 对比): {u_cnt} / {u_total} 场 ({u_cnt/u_total*100:.1f}%)")

    print("\n当前 HLTV Top 10:")
    for r in conn.execute("SELECT hltv_rank, name, hltv_points FROM teams WHERE hltv_rank IS NOT NULL ORDER BY hltv_rank LIMIT 10").fetchall():
        print(f"  #{r['hltv_rank']:<2} {r['name']:<16} ({r['hltv_points']} pts)")


def main() -> None:
    parser = argparse.ArgumentParser(description="CS2 / HLTV SQLite 关联数据库工具")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init")
    sub.add_parser("sync-ranking")
    sub.add_parser("sync-tyloo")
    sub.add_parser("sync-events")
    p_res = sub.add_parser("sync-results")
    p_res.add_argument("--limit", type=int, default=100)
    p_mkt = sub.add_parser("sync-markets")
    p_mkt.add_argument("--limit", type=int, default=20)
    p_int = sub.add_parser("sync-intel")
    p_int.add_argument("--limit", type=int, default=30)
    p_mp = sub.add_parser("sync-map-pool")
    p_mp.add_argument("--teams", type=str, default="", help="逗号分隔的 team_id，例如 4863,8297")
    p_mp.add_argument("--top", type=int, default=5, help="未指定 --teams 时抓取前 N 支队伍")
    p_ps = sub.add_parser("sync-player-stats")
    p_ps.add_argument("--months", type=int, default=3)
    p_ps.add_argument("--min-maps", type=int, default=5)
    p_ps.add_argument("--max-pages", type=int, default=12)
    p_md = sub.add_parser("sync-match-details")
    p_md.add_argument("--limit", type=int, default=25)
    sub.add_parser("sync-all")
    sub.add_parser("stats")
    args = parser.parse_args()

    conn = open_db()
    try:
        if args.cmd == "init":
            print(f"已初始化: {DB_PATH}")
        elif args.cmd == "sync-ranking":
            sync_ranking(conn)
        elif args.cmd == "sync-tyloo":
            sync_tyloo(conn)
        elif args.cmd == "sync-events":
            sync_events(conn)
        elif args.cmd == "sync-results":
            sync_results(conn, limit=args.limit)
        elif args.cmd == "sync-markets":
            sync_markets(conn, limit=args.limit)
        elif args.cmd == "sync-intel":
            sync_intel(conn, limit=args.limit)
        elif args.cmd == "sync-map-pool":
            tids = [int(x.strip()) for x in args.teams.split(",") if x.strip().isdigit()] or None
            sync_map_pool(conn, team_ids=tids, top_n=args.top)
        elif args.cmd == "sync-player-stats":
            sync_player_stats(conn, months=args.months, min_maps=args.min_maps, max_pages=args.max_pages)
        elif args.cmd == "sync-match-details":
            sync_match_details(conn, limit=args.limit)
        elif args.cmd == "sync-all":
            print("[1/6] 同步近 3 个月 HLTV 排名快照...")
            sync_ranking(conn)
            print("[2/6] 同步 TYLOO 基准线 (VRS)...")
            sync_tyloo(conn)
            print("[3/6] 同步进行中/即将开赛赛事...")
            sync_events(conn)
            print("[4/6] 同步近期赛果 (100 场)...")
            sync_results(conn, limit=100)
            print("[5/6] 同步 HLTV 最新新闻情报...")
            sync_intel(conn, limit=30)
            print("[6/6] 同步 Polymarket CS2 实时盘口快照...")
            sync_markets(conn, limit=20)
            print_stats(conn)
        elif args.cmd == "stats":
            print_stats(conn)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
