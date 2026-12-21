# hltv-intel

An Agent Skill (`SKILL.md`) for full-spectrum **CS2 / HLTV intelligence**: fast public-page lookups, real-browser `/stats/*` & forum sentiment via [OpenCLI](https://github.com/jackwener/OpenCLI), Liquipedia cross-checks, and optional Polymarket EV auditing.

Works with **Antigravity**, **Codex**, **Claude Code**, and any agent supporting `SKILL.md`.

## Architecture

| Layer | Tool | Purpose |
|---|---|---|
| 1. Fast CLI | `scripts/hltv.py` | News, live/upcoming matches, results, world & historical rankings (up to Top 100), **3-month Rating 3.0 Player Explorer (`stats`)**, events, profiles, match details & multi-profile rotation |
| 2. Browser Bridge | `opencli-extensions/hltv/*.js` + `@jackwener/opencli` | Deep `/stats/*` views (`player-form`, `map-pool`, `player-duel`, `match-series`), plus `news`, `article` comments, and `forum` threads via your logged-in Chrome |
| 3. Cross-Check, DB & EV | `scripts/cs2_db.py`, `scripts/hltv_intel.py`, `scripts/ev_audit.py` | 11-table SQLite WAL database (`data/cs2_intel.db`), Liquipedia cross-check, forum noise filter, optional Polymarket CS2 market snapshots & net EV calculator |

## Quick Start

### 1. Python dependencies

```bash
python -m pip install -r scripts/requirements.txt
```

```bash
python scripts/hltv.py ranking --limit 3
python scripts/hltv.py matches --scope live
python scripts/hltv.py search "DENDELE"
```

### 2. Optional: OpenCLI extensions (for `/stats/*`, comments & forums)

```bash
npm install -g @jackwener/opencli
# Install the OpenCLI Chrome extension, then copy the custom HLTV commands:
mkdir -p ~/.opencli/clis/hltv
cp opencli-extensions/hltv/*.js ~/.opencli/clis/hltv/
opencli doctor
```

```bash
opencli hltv news --limit 10 -f json
opencli hltv article "<hltv-news-url>" --comments 20 -f json
opencli hltv forum "https://www.hltv.org/forums" --limit 25 -f json
```

### 3. SQLite relational database (`docs/cs2_db_schema.md`)

```bash
python scripts/cs2_db.py sync-all
python scripts/cs2_db.py sync-player-stats --months 3 --min-maps 5 --max-pages 12
python scripts/cs2_db.py sync-match-details --limit 25
python scripts/cs2_db.py sync-map-pool --top 10
python scripts/cs2_db.py stats
```

### 4. Optional: Liquipedia + forum noise filter + Polymarket EV

```bash
python scripts/hltv_intel.py --query "DENDELE"
python scripts/hltv_intel.py --query "Team Spirit" --forum-file comments.txt
python scripts/ev_audit.py --prob 0.62 --bid 0.52 --ask 0.54 --fee-rate 0.05 --notional 5
```

## Install as an Agent Skill

Copy this folder into your agent's skills directory:
- **Antigravity**: `<workspace>/.agents/skills/hltv-intel/`
- **Codex**: `~/.codex/skills/hltv-intel/`
- **Claude Code**: `~/.claude/skills/hltv-intel/`

## Sample Output (`python scripts/hltv.py ranking --limit 3`)

```json
{
  "ranking_date": { "year": 2026, "month": "december", "day": 14 },
  "teams": [
    { "position": 1, "team": "FURIA", "points": 1000, "change": 0 },
    { "position": 2, "team": "MOUZ", "points": 576, "change": 0 },
    { "position": 3, "team": "Spirit", "points": 523, "change": 0 }
  ],
  "source_url": "https://www.hltv.org/ranking/teams/2026/december/14"
}
```

## Disclaimer

Unofficial research tool. All match, news, and ranking data belongs to HLTV.org and Liquipedia. Rate-limit your queries and respect site verification gates (if `hltv.py` exits with code `3` / `verification_required`, switch to the OpenCLI browser workflow rather than bypassing challenges).

## License

[MIT-NC (Non-Commercial)](LICENSE)
