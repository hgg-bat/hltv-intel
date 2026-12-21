#!/usr/bin/env python3
"""Read public Counter-Strike information from HLTV.ORG as JSON."""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote, urljoin, urlparse

try:
    from curl_cffi import requests as http
except ImportError as exc:  # pragma: no cover - exercised only without dependencies
    raise SystemExit(
        "Missing dependency: curl_cffi. Run "
        "'python -m pip install -r scripts/requirements.txt' from the skill folder."
    ) from exc

try:
    from bs4 import BeautifulSoup, Tag
except ImportError as exc:  # pragma: no cover
    raise SystemExit(
        "Missing dependency: beautifulsoup4. Run "
        "'python -m pip install -r scripts/requirements.txt' from the skill folder."
    ) from exc


BASE = "https://www.hltv.org"
USER_AGENT_PROFILE = "chrome"


class HltvError(RuntimeError):
    """Base error raised for unusable HLTV responses."""


class HltvBlocked(HltvError):
    """HLTV returned a Cloudflare verification response."""


class HltvNotFound(HltvError):
    """HLTV returned 404 or a soft not-found page."""


def clean(value: str | None) -> str:
    return " ".join((value or "").split())


def node_text(node: Tag | None) -> str:
    return clean(node.get_text(" ", strip=True)) if node is not None else ""


def absolute(href: str | None) -> str | None:
    if not href:
        return None
    return urljoin(BASE + "/", href)


def iso_from_ms(value: str | int | None) -> str | None:
    if value in (None, ""):
        return None
    try:
        stamp = datetime.fromtimestamp(int(value) / 1000, tz=timezone.utc)
    except (TypeError, ValueError, OSError):
        return None
    return stamp.isoformat(timespec="seconds").replace("+00:00", "Z")


def iso_from_rfc2822(value: str) -> str | None:
    try:
        stamp = parsedate_to_datetime(value)
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        return stamp.astimezone(timezone.utc).isoformat(timespec="seconds").replace(
            "+00:00", "Z"
        )
    except (TypeError, ValueError, OverflowError):
        return None


def identifier(path: str | None, kind: str) -> int | None:
    if not path:
        return None
    match = re.search(rf"/{re.escape(kind)}/(\d+)(?:/|$)", urlparse(path).path)
    return int(match.group(1)) if match else None


def int_or_none(value: str | None) -> int | None:
    if value is None:
        return None
    match = re.search(r"-?\d+", value.replace(",", ""))
    return int(match.group()) if match else None


class HltvClient:
    """Small sequential client with one polite retry for ordinary pages."""

    def __init__(self, timeout: int = 30):
        self.timeout = timeout
        self.session = self._new_session()

    @staticmethod
    def _new_session() -> Any:
        return http.Session(impersonate=USER_AGENT_PROFILE)

    def get(self, target: str) -> dict[str, Any]:
        url = self._url(target)
        last_error: Exception | None = None
        for attempt in range(2):
            try:
                response = self.session.get(
                    url,
                    timeout=self.timeout,
                    allow_redirects=True,
                    headers={
                        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                        "Accept-Language": "en-US,en;q=0.9",
                    },
                )
            except Exception as exc:  # curl_cffi exposes several transport errors
                last_error = exc
                if attempt == 0:
                    time.sleep(1.0)
                    self.session = self._new_session()
                    continue
                raise HltvError(f"Request failed for {url}: {exc}") from exc

            body = response.content
            preview = body[:8000].decode("utf-8", errors="ignore")
            challenged = response.status_code == 403 or (
                response.status_code == 200
                and (
                    "Just a moment" in preview
                    or "__cf_chl_" in preview
                    or "正在进行安全验证" in preview
                    or "Enable JavaScript and cookies" in preview
                )
            )
            if challenged:
                last_error = HltvBlocked(
                    "HLTV returned a Cloudflare verification page. Use the "
                    "browser fallback in references/browser-fallback.md."
                )
                if attempt == 0:
                    time.sleep(1.5)
                    self.session = self._new_session()
                    continue
                raise last_error
            if response.status_code == 404:
                raise HltvNotFound(f"HLTV page not found: {url}")
            if response.status_code == 429:
                raise HltvError(
                    f"HLTV rate-limited the request (HTTP 429): {url}. Wait before retrying."
                )
            if response.status_code >= 400:
                raise HltvError(
                    f"HLTV returned HTTP {response.status_code} for {url}."
                )
            if "Page not found" in preview and "requested URL doesn't exist" in preview:
                raise HltvNotFound(f"HLTV page not found: {url}")
            return {"url": str(response.url), "content": body, "html": response.text}
        raise HltvError(str(last_error or f"Unable to fetch {url}"))

    @staticmethod
    def _url(target: str) -> str:
        if target.startswith("http://") or target.startswith("https://"):
            parsed = urlparse(target)
            if parsed.netloc not in {"www.hltv.org", "hltv.org"}:
                raise HltvError("Only public HLTV.ORG URLs are accepted.")
            return target
        if target.startswith("/"):
            return BASE + target
        return f"{BASE}/{target}"


def soup_for(response: dict[str, Any], parser: str = "lxml") -> BeautifulSoup:
    return BeautifulSoup(response["content"], parser)


def parse_news(response: dict[str, Any]) -> list[dict[str, Any]]:
    soup = BeautifulSoup(response["content"], "xml")
    items: list[dict[str, Any]] = []
    for item in soup.find_all("item"):
        title = clean(item.title.get_text()) if item.title else ""
        link = item.link.get_text(strip=True) if item.link else ""
        description = item.find("description")
        published = item.pubDate.get_text(strip=True) if item.pubDate else ""
        items.append(
            {
                "title": title,
                "summary": clean(description.get_text()) if description else "",
                "published_at": iso_from_rfc2822(published),
                "url": link,
                "news_id": identifier(link, "news"),
            }
        )
    return items


def parse_article(response: dict[str, Any]) -> dict[str, Any]:
    soup = soup_for(response)
    article = soup.select_one("article.newsitem")
    if article is None:
        raise HltvNotFound(f"News article not found at {response['url']}")
    date_node = article.select_one(".article-info .date[data-unix]")
    paragraphs = []
    for paragraph in article.select(".newstext-con p.news-block"):
        text = clean(paragraph.get_text(" ", strip=True))
        if text:
            paragraphs.append(text)
    return {
        "news_id": identifier(response["url"], "news"),
        "title": node_text(article.select_one("h1.headline")),
        "summary": node_text(article.select_one("p.headertext")),
        "author": node_text(article.select_one(".authorName")) or None,
        "published_at": iso_from_ms(date_node.get("data-unix") if date_node else None),
        "paragraphs": paragraphs,
        "body": "\n\n".join(paragraphs),
        "source_url": response["url"],
    }


def parse_search(response: dict[str, Any]) -> list[dict[str, Any]]:
    soup = soup_for(response)
    results: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for anchor in soup.select("a[data-result-type][href]"):
        kind = clean(anchor.get("data-result-type", "")).lower()
        href = anchor.get("href", "")
        key = (kind, href)
        if key in seen:
            continue
        seen.add(key)
        results.append(
            {
                "type": kind,
                "id": int_or_none(anchor.get("data-result-id")),
                "position": int_or_none(anchor.get("data-result-position")),
                "name": node_text(anchor),
                "url": absolute(href),
            }
        )
    return results


def parse_matches(response: dict[str, Any]) -> list[dict[str, Any]]:
    soup = soup_for(response)
    matches: list[dict[str, Any]] = []
    for node in soup.select(".match-wrapper[data-match-id]"):
        is_live = node.get("live") == "true" or (
            node.find_parent(class_="liveMatchesSection") is not None
        )
        teams = [node_text(x) for x in node.select(".match-teamname")]
        team_names = (teams + [None, None])[:2]
        team_ids = [int_or_none(node.get("team1")), int_or_none(node.get("team2"))]
        scores: list[dict[str, int] | None] = []
        if is_live:
            for score_node in node.select(".match-team-score"):
                match = re.search(
                    r"(\d+)\s*\(\s*(\d+)\s*\)",
                    score_node.get_text(" ", strip=True),
                )
                scores.append(
                    {
                        "current_map_score": int(match.group(1)),
                        "maps_won": int(match.group(2)),
                    }
                    if match
                    else None
                )
        while len(scores) < 2:
            scores.append(None)
        time_node = node.select_one(".match-time[data-unix]")
        zone_node = node.find_parent(attrs={"data-zonedgrouping-entry-unix": True})
        stamp = (
            time_node.get("data-unix")
            if time_node is not None
            else zone_node.get("data-zonedgrouping-entry-unix") if zone_node else None
        )
        event_node = node.select_one(".match-event[data-event-headline]")
        metas = [
            node_text(x)
            for x in node.select(".match-info .match-meta")
            if node_text(x)
        ]
        fmt = next((x for x in metas if x.lower() != "live"), None)
        link = node.select_one("a[href^='/matches/']")
        href = link.get("href") if link is not None else None
        matches.append(
            {
                "match_id": int(node.get("data-match-id")),
                "status": "live" if is_live else "scheduled",
                "scheduled_at": iso_from_ms(stamp),
                "event": (
                    clean(event_node.get("data-event-headline")) if event_node else None
                ),
                "event_id": int_or_none(node.get("data-event-id")),
                "stage": node_text(node.select_one(".match-stage")) or None,
                "format": fmt,
                "teams": [
                    {
                        "name": team_names[0],
                        "team_id": team_ids[0],
                        "score": scores[0],
                    },
                    {
                        "name": team_names[1],
                        "team_id": team_ids[1],
                        "score": scores[1],
                    },
                ],
                "url": absolute(href),
            }
        )
    return matches


def parse_results(response: dict[str, Any]) -> list[dict[str, Any]]:
    soup = soup_for(response)
    results: list[dict[str, Any]] = []
    for node in soup.select(".result-con"):
        anchor = node.select_one("a[href^='/matches/']")
        href = anchor.get("href") if anchor is not None else None
        team_nodes = node.select(".team")
        team_names = [node_text(x) for x in team_nodes]
        score_match = re.search(r"(\d+)\s*-\s*(\d+)", node_text(node.select_one(".result-score")))
        winner_node = node.select_one(".team.team-won")
        results.append(
            {
                "match_id": identifier(href, "matches"),
                "played_at": iso_from_ms(node.get("data-zonedgrouping-entry-unix")),
                "event": node_text(node.select_one(".event-name")) or None,
                "format_or_map": node_text(node.select_one(".map-text")) or None,
                "teams": [
                    {"name": team_names[0] if team_names else None},
                    {"name": team_names[1] if len(team_names) > 1 else None},
                ],
                "score": {
                    "home": int(score_match.group(1)) if score_match else None,
                    "away": int(score_match.group(2)) if score_match else None,
                },
                "winner": node_text(winner_node) or None,
                "url": absolute(href),
            }
        )
    return results


def parse_ranking(response: dict[str, Any]) -> dict[str, Any]:
    soup = soup_for(response)
    teams: list[dict[str, Any]] = []
    for node in soup.select(".ranked-team"):
        team_link = node.select_one("a.moreLink[href^='/team/']")
        points_node = node.select_one(".teamLine .points")
        change_node = node.select_one(".change")
        change_text = node_text(change_node).replace("−", "-")
        change = int_or_none(change_text) or 0
        roster = []
        for player in node.select(".lineup-con a.pointer[href^='/player/']"):
            nick_node = player.select_one(".nick")
            roster.append(
                {
                    "nickname": node_text(nick_node) or node_text(player).split()[0],
                    "url": absolute(player.get("href")),
                }
            )
        teams.append(
            {
                "position": int_or_none(node_text(node.select_one(".position"))),
                "team": node_text(node.select_one(".teamLine .name")),
                "points": int_or_none(points_node.get("title") if points_node else None)
                if points_node and points_node.get("title")
                else int_or_none(node_text(points_node)),
                "change": change,
                "roster": roster,
                "url": absolute(team_link.get("href") if team_link else None),
            }
        )
    match = re.search(
        r"/ranking/teams/(\d{4})/([a-z]+)/(\d{1,2})", urlparse(response["url"]).path
    )
    ranking_date = (
        {"year": int(match.group(1)), "month": match.group(2), "day": int(match.group(3))}
        if match
        else None
    )
    return {
        "ranking_date": ranking_date,
        "teams": teams,
        "source_url": response["url"],
    }


def _date_values(node: Tag) -> list[int]:
    values: list[int] = []
    for stamp in node.select("[data-unix]"):
        number = int_or_none(stamp.get("data-unix"))
        if number is not None:
            values.append(number)
    return values


def parse_events(response: dict[str, Any]) -> list[dict[str, Any]]:
    soup = soup_for(response)
    events: list[dict[str, Any]] = []
    seen: set[str] = set()

    for node in soup.select("a.ongoing-event[href^='/events/']"):
        href = node.get("href", "")
        if href in seen:
            continue
        seen.add(href)
        stamps = _date_values(node)
        events.append(
            {
                "status": "ongoing",
                "event_id": identifier(href, "events"),
                "name": node_text(node.select_one(".event-name-small .text-ellipsis"))
                or clean(node.select_one("img.logo").get("alt", "") if node.select_one("img.logo") else ""),
                "location": None,
                "start_at": iso_from_ms(min(stamps)) if stamps else None,
                "end_at": iso_from_ms(max(stamps)) if stamps else None,
                "prize_or_type": None,
                "teams_count": None,
                "url": absolute(href),
            }
        )

    for node in soup.select("a.big-event[href^='/events/']"):
        href = node.get("href", "")
        if href in seen:
            continue
        seen.add(href)
        stamps = _date_values(node)
        values = [node_text(x) for x in node.select(".additional-info .col-value")]
        teams_count = int_or_none(values[2]) if len(values) > 2 else None
        events.append(
            {
                "status": "upcoming",
                "event_id": identifier(href, "events"),
                "name": node_text(node.select_one(".big-event-name")),
                "location": node_text(node.select_one(".big-event-location")) or None,
                "start_at": iso_from_ms(min(stamps)) if stamps else None,
                "end_at": iso_from_ms(max(stamps)) if stamps else None,
                "prize_or_type": values[1] if len(values) > 1 else None,
                "teams_count": teams_count,
                "url": absolute(href),
            }
        )
    return events


def parse_team(response: dict[str, Any]) -> dict[str, Any]:
    soup = soup_for(response)
    name_node = soup.select_one("h1.profile-team-name")
    if name_node is None:
        raise HltvNotFound(f"Team profile not found at {response['url']}")
    ranking_stats = []
    for row in soup.select(".profile-team-stat"):
        label = node_text(row.select_one(".regional-name-full") or row.find("b"))
        if not label:
            label = clean(row.get_text(" ", strip=True))
        value = node_text(row.select_one(".right"))
        ranking_stats.append({"label": label, "value": value})
    roster = []
    for player in soup.select(".bodyshot-team a[href^='/player/']"):
        flag = player.select_one("img.flag")
        role = player.select_one(".role-pill")
        roster.append(
            {
                "nickname": clean(player.get("title") or node_text(player)),
                "real_name": clean(player.select_one("img.bodyshot-team-img").get("title", ""))
                if player.select_one("img.bodyshot-team-img")
                else None,
                "country": clean(flag.get("alt", "")) if flag else None,
                "role": clean(role.get("title", "")) if role else None,
                "url": absolute(player.get("href")),
            }
        )
    return {
        "team_id": identifier(response["url"], "team"),
        "name": node_text(name_node),
        "country": node_text(soup.select_one(".team-country")) or None,
        "profile_stats": ranking_stats,
        "roster": roster,
        "source_url": response["url"],
    }


def parse_player(response: dict[str, Any]) -> dict[str, Any]:
    soup = soup_for(response)
    nickname_node = soup.select_one(".playerNickname")
    if nickname_node is None:
        raise HltvNotFound(f"Player profile not found at {response['url']}")
    stats = []
    for row in soup.select(".player-stat"):
        stats.append(
            {
                "metric": node_text(row.find("b")),
                "value": node_text(row.select_one(".statsVal")),
            }
        )
    team_link = soup.select_one(".playerTeam a[href^='/team/']")
    flag = soup.select_one(".playerProfile img.flag")
    age_node = soup.select_one(".playerAge [itemprop='text']")
    dob_row = soup.select_one(".playerAge .dob-popup-row")
    born = node_text(dob_row)
    if born.lower().startswith("born "):
        born = born[5:].strip()
    return {
        "player_id": identifier(response["url"], "player"),
        "nickname": node_text(nickname_node),
        "real_name": node_text(soup.select_one(".playerRealname")),
        "country": clean(flag.get("alt", "")) if flag else None,
        "age": node_text(age_node) or None,
        "born": born or None,
        "current_team": (
            {"name": node_text(team_link), "url": absolute(team_link.get("href"))}
            if team_link is not None
            else None
        ),
        "recent_form_or_role_stats": stats,
        "source_url": response["url"],
    }


def parse_match(response: dict[str, Any]) -> dict[str, Any]:
    soup = soup_for(response)
    page = soup.select_one(".match-page")
    if page is None:
        raise HltvNotFound(f"Match page not found at {response['url']}")

    team_nodes = page.select(".teamsBox .team")
    teams: list[dict[str, Any]] = []
    for node in team_nodes[:2]:
        link = node.select_one("a[href^='/team/']")
        name_node = node.select_one(".teamName")
        score_node = node.select_one(".won, .lost")
        teams.append(
            {
                "name": node_text(name_node),
                "team_id": identifier(link.get("href") if link else None, "team"),
                "url": absolute(link.get("href") if link else None),
                "score": int_or_none(node_text(score_node)),
            }
        )

    event_link = page.select_one(".timeAndEvent .event a[href^='/events/']")
    time_node = page.select_one(".timeAndEvent .time[data-unix]")
    info_box = page.select_one(".veto-box .preformatted-text")
    info_text = info_box.get_text("\n", strip=True) if info_box else ""
    info_lines = [clean(line) for line in info_text.splitlines() if clean(line)]
    maps = []
    for map_node in page.select(".mapholder"):
        results_node = map_node.select_one(".results.played")
        if results_node is None:
            continue
        names = [node_text(x) for x in results_node.select(".results-teamname")]
        scores = [node_text(x) for x in results_node.select(".results-team-score")]
        stats_link = results_node.select_one("a.results-stats[href]")
        maps.append(
            {
                "map": node_text(map_node.select_one(".mapname")),
                "teams": [
                    {"name": names[0] if names else None, "score": int_or_none(scores[0]) if scores else None},
                    {"name": names[1] if len(names) > 1 else None, "score": int_or_none(scores[1]) if len(scores) > 1 else None},
                ],
                "half_scores": node_text(results_node.select_one(".results-center-half-score")) or None,
                "stats_url": absolute(stats_link.get("href") if stats_link else None),
            }
        )

    stats_tables = []
    all_stats = page.select_one("#all-content")
    if all_stats is not None:
        for table in all_stats.select("table.totalstats"):
            team_name = node_text(table.select_one("tr.header-row .teamName"))
            players = []
            for row in table.select("tr"):
                if "header-row" in (row.get("class") or []):
                    continue
                player_cell = row.select_one("td.players")
                if player_cell is None:
                    continue
                link = player_cell.select_one("a[href^='/player/']")
                flag = player_cell.select_one("img.flag")
                nickname = node_text(player_cell.select_one(".player-nick"))
                if not nickname and link is not None:
                    nickname = node_text(link)

                def cell(selector: str) -> str | None:
                    value = node_text(row.select_one(selector))
                    return value or None

                players.append(
                    {
                        "nickname": nickname,
                        "country": clean(flag.get("alt", "")) if flag else None,
                        "player_id": identifier(link.get("href") if link else None, "player"),
                        "url": absolute(link.get("href") if link else None),
                        "kd": cell(".kd.traditional-data"),
                        "round_swing": cell(".roundSwing"),
                        "adr": cell(".adr.traditional-data"),
                        "kast": cell(".kast.traditional-data"),
                        "rating": cell(".rating"),
                    }
                )
            if team_name or players:
                stats_tables.append({"team": team_name, "players": players})

    status = node_text(page.select_one(".timeAndEvent .countdown")) or None
    return {
        "match_id": identifier(response["url"], "matches"),
        "status": status,
        "scheduled_at": iso_from_ms(time_node.get("data-unix") if time_node else None),
        "event": node_text(event_link) or None,
        "event_id": identifier(event_link.get("href") if event_link else None, "events"),
        "event_url": absolute(event_link.get("href") if event_link else None),
        "teams": teams,
        "format_and_notes": info_lines,
        "maps": maps,
        "player_stats": stats_tables,
        "source_url": response["url"],
    }


def resolve_entity(client: HltvClient, value: str, kind: str) -> str:
    if value.startswith(("http://", "https://", "/")) or re.match(
        rf"^{kind}/\d+/", value
    ):
        return client._url(value)
    response = client.get(f"/search?query={quote(value)}")
    candidates = [x for x in parse_search(response) if x["type"] == kind]
    if not candidates:
        raise HltvNotFound(f"No {kind} search result for {value!r}.")
    for candidate in candidates:
        if clean(candidate["name"]).casefold() == clean(value).casefold():
            return candidate["url"]
    return candidates[0]["url"]


def filtered(items: list[dict[str, Any]], limit: int, predicate: Any = None) -> list[dict[str, Any]]:
    if predicate is not None:
        items = [item for item in items if predicate(item)]
    return items[: max(limit, 0)]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="hltv.py",
        description="Read public HLTV.ORG Counter-Strike information as JSON.",
    )
    parser.add_argument("--timeout", type=int, default=30, help="HTTP timeout in seconds")
    subparsers = parser.add_subparsers(dest="command", required=True)

    news = subparsers.add_parser("news", help="latest news from HLTV RSS")
    news.add_argument("--limit", type=int, default=10)

    article = subparsers.add_parser("article", help="full text of a news URL or path")
    article.add_argument("target")

    search = subparsers.add_parser("search", help="search HLTV")
    search.add_argument("query")
    search.add_argument(
        "--type",
        choices=["all", "team", "player", "news", "event", "match"],
        default="all",
    )
    search.add_argument("--limit", type=int, default=20)

    matches = subparsers.add_parser("matches", help="live and upcoming matches")
    matches.add_argument("--scope", choices=["all", "live", "upcoming"], default="all")
    matches.add_argument("--limit", type=int, default=50)

    results = subparsers.add_parser("results", help="recent results")
    results.add_argument("--limit", type=int, default=20)

    ranking = subparsers.add_parser("ranking", help="HLTV world team ranking")
    ranking.add_argument("--limit", type=int, default=20)
    ranking.add_argument("--date", help="Historical snapshot, YYYY-MM-DD")

    events = subparsers.add_parser("events", help="ongoing and upcoming events")
    events.add_argument(
        "--status", choices=["all", "ongoing", "upcoming"], default="all"
    )
    events.add_argument("--limit", type=int, default=30)

    team = subparsers.add_parser("team", help="team summary, by name or HLTV path")
    team.add_argument("target")

    player = subparsers.add_parser("player", help="player summary, by name or HLTV path")
    player.add_argument("target")

    match = subparsers.add_parser("match", help="match score, maps and player stats")
    match.add_argument("target")
    return parser


def run(args: argparse.Namespace) -> dict[str, Any]:
    client = HltvClient(args.timeout)
    if args.command == "news":
        response = client.get("/rss/news")
        return {
            "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
            "source_url": response["url"],
            "items": filtered(parse_news(response), args.limit),
        }
    if args.command == "article":
        target = args.target
        if not target.startswith(("http://", "https://", "/")) and re.match(r"^news/\d+/", target):
            target = "/" + target
        return parse_article(client.get(target))
    if args.command == "search":
        url = f"/search?query={quote(args.query)}"
        items = parse_search(client.get(url))
        if args.type != "all":
            items = [x for x in items if x["type"] == args.type]
        return {"query": args.query, "source_url": BASE + url, "results": items[: max(args.limit, 0)]}
    if args.command == "matches":
        items = parse_matches(client.get("/matches"))
        if args.scope == "live":
            items = [x for x in items if x["status"] == "live"]
        elif args.scope == "upcoming":
            items = [x for x in items if x["status"] == "scheduled"]
        return {
            "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
            "source_url": BASE + "/matches",
            "items": filtered(items, args.limit),
        }
    if args.command == "results":
        return {
            "source_url": BASE + "/results",
            "items": filtered(parse_results(client.get("/results")), args.limit),
        }
    if args.command == "ranking":
        path = "/ranking/teams"
        if args.date:
            try:
                chosen = date.fromisoformat(args.date)
            except ValueError as exc:
                raise HltvError("--date must use YYYY-MM-DD.") from exc
            path = f"/ranking/teams/{chosen.year}/{chosen.strftime('%B').lower()}/{chosen.day}"
        payload = parse_ranking(client.get(path))
        payload["teams"] = payload["teams"][: max(args.limit, 0)]
        return payload
    if args.command == "events":
        items = parse_events(client.get("/events"))
        if args.status != "all":
            items = [x for x in items if x["status"] == args.status]
        return {
            "source_url": BASE + "/events",
            "items": filtered(items, args.limit),
        }
    if args.command == "team":
        response = client.get(resolve_entity(client, args.target, "team"))
        return parse_team(response)
    if args.command == "player":
        response = client.get(resolve_entity(client, args.target, "player"))
        return parse_player(response)
    if args.command == "match":
        return parse_match(client.get(args.target))
    raise HltvError(f"Unknown command: {args.command}")


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except AttributeError:
        pass
    parser = build_parser()
    args = parser.parse_args()
    try:
        payload = run(args)
    except HltvBlocked as exc:
        print(json.dumps({"error": "verification_required", "message": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 3
    except HltvNotFound as exc:
        print(json.dumps({"error": "not_found", "message": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 4
    except HltvError as exc:
        print(json.dumps({"error": "hltv_error", "message": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
