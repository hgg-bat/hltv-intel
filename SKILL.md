---
name: hltv-intel
description: >-
  Full-spectrum HLTV / CS2 intelligence skill combining fast public-page lookups (matches, results, rankings, events, profiles, news), real-browser deep stats & forum sentiment via OpenCLI, Liquipedia cross-checks, and optional Polymarket EV auditing. Use for CS2 match analysis, roster/transfer/retirement tracking, awards, and forum signal filtering.
---

# HLTV / CS2 Intelligence (`hltv-intel`)

Three-layer workflow for Counter-Strike 2 research — not just box scores, also news confirmations and high-signal forum sentiment.

## Layer 1 — Fast Primary CLI (`scripts/hltv.py`)

Install deps once from this skill directory:

```bash
python -m pip install -r scripts/requirements.txt
```

```bash
python scripts/hltv.py news --limit 10
python scripts/hltv.py matches --scope live
python scripts/hltv.py matches --scope upcoming --limit 20
python scripts/hltv.py results --limit 20
python scripts/hltv.py ranking --limit 100
python scripts/hltv.py ranking --date 2026-12-01 --limit 100
python scripts/hltv.py events --status ongoing
python scripts/hltv.py search "DENDELE"
python scripts/hltv.py team "DENDELE"
python scripts/hltv.py player "ZywOo"
python scripts/hltv.py stats --months 3 --status active --team-level top30 --min-maps 5 --limit 100
python scripts/hltv.py article "<hltv-news-url>"
python scripts/hltv.py match "<hltv-match-url>"
```

If HLTV returns a verification page (`verification_required`, exit code `3`), do not attempt to bypass it — switch to Layer 2 or see [references/browser-fallback.md](references/browser-fallback.md).

## Layer 2 — Deep `/stats/*` & Forum Sentiment (OpenCLI Browser Bridge)

Requires `@jackwener/opencli` (`npm i -g @jackwener/opencli`) + the OpenCLI Chrome extension. Copy `opencli-extensions/hltv/*.js` into `~/.opencli/clis/hltv/` to enable `news`, `article` (with comments), and `forum`.

```bash
# Built-in OpenCLI HLTV commands
opencli hltv search s1mple --limit 5 -f json
opencli hltv team-map-pool 4863/tyloo -f json
opencli hltv player-form --player 7998/s1mple --limit 30 -f json
opencli hltv player-duel <playerA> <playerB> -f json
opencli hltv match-series <match-url> -f json

# Included custom extensions
opencli hltv news --limit 15 -f json
opencli hltv article "<hltv-news-url>" --comments 20 -f json
opencli hltv forum "https://www.hltv.org/forums" --limit 25 -f json
```

## Layer 3 — Cross-Checks, Noise Filtering & Optional EV Audit

```bash
# Cross-check Liquipedia CS2 + optional active Polymarket CS2 markets
python scripts/hltv_intel.py --query "DENDELE" --save

# Filter copied HLTV forum/comment text (strips bait/meme/copium noise)
python scripts/hltv_intel.py --query "Team Spirit" --forum-file comments.txt

# Optional: Polymarket net EV / dynamic fee / Maker vs Taker calculator
python scripts/ev_audit.py --prob 0.62 --bid 0.52 --ask 0.54 --fee-rate 0.05 --notional 5
```

## Source Tiers & Field Rules

| Tier | Source | Weight |
|---|---|---|
| **Tier 1** | HLTV news, official team/player/TO announcements | Major probability update |
| **Tier 2** | Known reporters, Liquipedia updates, multi-source corroboration | Moderate update (note unconfirmed risk) |
| **Tier 3** | High-signal forum comments, scrim/FACEIT clues | Minor nudge only — never standalone conviction |

- Always cite `source_url` and publish/snapshot timestamp.
- For live matches, distinguish `current_map_score` from `maps_won`.
- Leave unconfirmed motives, injuries, or reschedule reasons blank.
