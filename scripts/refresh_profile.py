#!/usr/bin/env python3
"""Refresh profile SVGs and the latest-public-repositories README section."""

from __future__ import annotations

import html
import json
import os
import re
import shutil
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
USERNAME = "Monika280803"
API = "https://api.github.com"
GQL = "https://api.github.com/graphql"
GENERATED = ROOT / "assets" / "generated"
README = ROOT / "README.md"
GOLD = "#D4AF37"
CHAMPAGNE = "#F5D77B"
INK = "#080808"
CARD = "#141414"
MUTED = "#AAA28F"


def request_json(url: str, token: str, payload: dict[str, Any] | None = None) -> tuple[Any, Any]:
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "Monika280803-profile-dashboard",
    }
    if body is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as response:
            return json.load(response), response.headers
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"GitHub API request failed ({exc.code}) for {url}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Could not reach the GitHub API for {url}: {exc.reason}") from exc


def rest(url: str, token: str) -> tuple[Any, Any]:
    return request_json(url, token)


def graphql(query: str, variables: dict[str, str], token: str) -> dict[str, Any]:
    result, _ = request_json(GQL, token, {"query": query, "variables": variables})
    if result.get("errors"):
        messages = "; ".join(error.get("message", "Unknown GraphQL error") for error in result["errors"])
        raise RuntimeError(f"GitHub GraphQL query failed: {messages}")
    if not result.get("data"):
        raise RuntimeError("GitHub GraphQL returned no data.")
    return result["data"]


def next_url(headers: Any) -> str | None:
    link = headers.get("Link", "")
    for part in link.split(","):
        match = re.match(r'\s*<([^>]+)>;\s*rel="([^"]+)"', part)
        if match and match.group(2) == "next":
            return match.group(1)
    return None


def fetch_repositories(token: str) -> list[dict[str, Any]]:
    url = f"{API}/users/{USERNAME}/repos?type=owner&sort=updated&per_page=100"
    repos: list[dict[str, Any]] = []
    while url:
        page, headers = rest(url, token)
        repos.extend(repo for repo in page if not repo.get("fork") and not repo.get("archived"))
        url = next_url(headers)
    return repos


def contributions(token: str, start: datetime, end: datetime) -> dict[str, Any]:
    query = """
    query($login: String!, $from: DateTime!, $to: DateTime!) {
      user(login: $login) {
        contributionsCollection(from: $from, to: $to) {
          totalCommitContributions
          contributionCalendar {
            totalContributions
            weeks {
              contributionDays {
                date
                contributionCount
              }
            }
          }
        }
      }
    }
    """
    data = graphql(
        query,
        {
            "login": USERNAME,
            "from": start.isoformat().replace("+00:00", "Z"),
            "to": end.isoformat().replace("+00:00", "Z"),
        },
        token,
    )
    user = data.get("user")
    if not user:
        raise RuntimeError(f"GitHub did not return a contribution profile for {USERNAME}.")
    return user["contributionsCollection"]


def total_commits(token: str, end: datetime) -> int:
    fields = []
    for year in range(2008, end.year + 1):
        for month in (1, 7):
            start = datetime(year, month, 1, tzinfo=timezone.utc)
            if start > end:
                continue
            end_month = month + 5
            interval_end = (
                datetime(year + 1, 1, 1, tzinfo=timezone.utc) - timedelta(seconds=1)
                if end_month == 12
                else datetime(year, end_month + 1, 1, tzinfo=timezone.utc) - timedelta(seconds=1)
            )
            interval_end = min(interval_end, end)
            fields.append(
                f'c{year}h{month}: contributionsCollection('
                f'from: "{start.isoformat().replace("+00:00", "Z")}", '
                f'to: "{interval_end.isoformat().replace("+00:00", "Z")}") '
                "{ totalCommitContributions }"
            )
    query = f'query {{ user(login: "{USERNAME}") {{ {" ".join(fields)} }} }}'
    data = graphql(query, {}, token)
    user = data.get("user")
    if not user:
        raise RuntimeError(f"GitHub did not return a commit profile for {USERNAME}.")
    return sum(int(collection["totalCommitContributions"]) for collection in user.values())


def search_count(query: str, token: str) -> int:
    url = f"{API}/search/issues?{urllib.parse.urlencode({'q': query, 'per_page': 1})}"
    result, _ = rest(url, token)
    return int(result["total_count"])


def get_calendar(token: str, start: datetime, end: datetime) -> tuple[list[dict[str, Any]], int]:
    result = contributions(token, start, end)
    days = [
        day
        for week in result["contributionCalendar"]["weeks"]
        for day in week["contributionDays"]
    ]
    return days, int(result["contributionCalendar"]["totalContributions"])


def current_and_best_streak(days: list[dict[str, Any]]) -> tuple[int, int]:
    counts = {
        date.fromisoformat(entry["date"]): int(entry["contributionCount"])
        for entry in days
    }
    today = datetime.now(timezone.utc).date()
    current_day = today if counts.get(today, 0) else today - timedelta(days=1)
    current = 0
    while counts.get(current_day, 0) > 0:
        current += 1
        current_day -= timedelta(days=1)

    best = 0
    run = 0
    previous: date | None = None
    for day in sorted(counts):
        if counts[day] > 0:
            run = run + 1 if previous == day - timedelta(days=1) else 1
            best = max(best, run)
            previous = day
        else:
            run = 0
            previous = day
    return current, best


def svg_text(value: object) -> str:
    return html.escape(str(value), quote=True)


def write_stats(
    repos: list[dict[str, Any]],
    commits: int,
    pull_requests: int,
    issues: int,
    streak: int,
    best_streak: int,
    token: str,
) -> None:
    stars = sum(int(repo.get("stargazers_count", 0)) for repo in repos)
    languages: dict[str, int] = {}
    for repo in repos:
        language_url = repo.get("languages_url")
        if not language_url:
            continue
        language_data, _ = rest(language_url, token)
        for language, size in language_data.items():
            languages[language] = languages.get(language, 0) + int(size)
    top_languages = sorted(languages.items(), key=lambda item: (-item[1], item[0]))[:5]
    language_line = "  ·  ".join(name for name, _ in top_languages) or "No public language data"
    values = [
        ("TOTAL COMMITS", commits),
        ("PUBLIC REPO STARS", stars),
        ("PULL REQUESTS", pull_requests),
        ("ISSUES OPENED", issues),
    ]
    blocks = []
    for index, (label, value) in enumerate(values):
        x = 28 + index * 265
        blocks.append(
            f'<g><rect x="{x}" y="74" width="245" height="100" rx="13" fill="{CARD}" stroke="#80632d"/>'
            f'<text x="{x + 19}" y="108" fill="{MUTED}" font-family="Arial,sans-serif" font-size="11" font-weight="700" letter-spacing="1">{svg_text(label)}</text>'
            f'<text x="{x + 19}" y="151" fill="{CHAMPAGNE}" font-family="Arial,sans-serif" font-size="34" font-weight="700">{value:,}</text></g>'
        )
    labels = "".join(blocks)
    today = datetime.now(timezone.utc).date().isoformat()
    content = f"""<svg xmlns="http://www.w3.org/2000/svg" width="1120" height="280" viewBox="0 0 1120 280" role="img" aria-labelledby="title desc">
  <title id="title">GitHub profile statistics for {USERNAME}</title>
  <desc id="desc">GitHub commit contributions, public repository stars, authored pull requests, authored issues, top languages and streaks for the last 365 days, refreshed {today}.</desc>
  <rect x="1" y="1" width="1118" height="278" rx="20" fill="{INK}" stroke="#80632d" stroke-width="2"/>
  <text x="28" y="40" fill="{CHAMPAGNE}" font-family="Arial,sans-serif" font-size="13" font-weight="700" letter-spacing="2">GITHUB ENGINEERING SNAPSHOT</text>
  <text x="1092" y="40" fill="{MUTED}" font-family="Arial,sans-serif" font-size="11" text-anchor="end">REFRESHED {today}</text>
  {labels}
  <text x="29" y="215" fill="{GOLD}" font-family="Arial,sans-serif" font-size="11" font-weight="700" letter-spacing="1.4">TOP LANGUAGES</text>
  <text x="170" y="215" fill="#FFFFFF" font-family="Arial,sans-serif" font-size="14">{svg_text(language_line)}</text>
  <text x="29" y="249" fill="{GOLD}" font-family="Arial,sans-serif" font-size="11" font-weight="700" letter-spacing="1.4">CONTRIBUTION STREAK</text>
  <text x="214" y="249" fill="#FFFFFF" font-family="Arial,sans-serif" font-size="14">{streak} days current  ·  {best_streak} days best (365d)</text>
</svg>
"""
    (GENERATED / "stats.svg").write_text(content, encoding="utf-8")


def write_activity(days: list[dict[str, Any]], total: int) -> None:
    counts = {
        date.fromisoformat(day["date"]): int(day["contributionCount"])
        for day in days
    }
    end = datetime.now(timezone.utc).date()
    window_start = end - timedelta(days=364)
    start = window_start - timedelta(days=(window_start.weekday() + 1) % 7)
    window_start = end - timedelta(days=364)
    max_count = max(
        (count for day, count in counts.items() if window_start <= day <= end),
        default=0,
    )
    cells = []
    for index in range(371):
        cell_date = start + timedelta(days=index)
        count = counts.get(cell_date, 0)
        level = 0 if count == 0 else min(4, 1 + (4 * count // max(1, max_count)))
        x = 50 + (index // 7) * 19
        y = 72 + (index % 7) * 16
        color = ["#17140C", "#59451A", "#80632D", "#B8860B", "#F5D77B"][level]
        if window_start <= cell_date <= end:
            cells.append(
                f'<rect x="{x}" y="{y}" width="12" height="10" rx="2" fill="{color}">'
                f'<title>{cell_date.isoformat()}: {count} contributions</title></rect>'
            )
    month_labels = []
    seen_months: set[tuple[int, int]] = set()
    for index in range(371):
        cell_date = start + timedelta(days=index)
        week = index // 7
        key = (cell_date.year, cell_date.month)
        if window_start <= cell_date <= end and cell_date.day <= 7 and key not in seen_months:
            seen_months.add(key)
            month_labels.append(
                f'<text x="{50 + week * 19}" y="54" fill="{MUTED}" font-family="Arial,sans-serif" font-size="10">{cell_date.strftime("%b")}</text>'
            )
    today = datetime.now(timezone.utc).date().isoformat()
    content = f"""<svg xmlns="http://www.w3.org/2000/svg" width="1120" height="245" viewBox="0 0 1120 245" role="img" aria-labelledby="title desc">
  <title id="title">{USERNAME} GitHub contribution activity</title>
  <desc id="desc">Actual GitHub contribution calendar for the last 365 days: {total} contributions. Hover individual cells for daily counts.</desc>
  <rect x="1" y="1" width="1118" height="243" rx="18" fill="{INK}" stroke="#80632d" stroke-width="2"/>
  <text x="28" y="32" fill="{CHAMPAGNE}" font-family="Arial,sans-serif" font-size="13" font-weight="700" letter-spacing="1.8">CONTRIBUTION ACTIVITY · LAST 365 DAYS</text>
  <text x="1090" y="32" fill="{MUTED}" font-family="Arial,sans-serif" font-size="11" text-anchor="end">{total:,} contributions · {today}</text>
  {''.join(month_labels)}
  <text x="28" y="91" fill="{MUTED}" font-family="Arial,sans-serif" font-size="10">Mon</text>
  <text x="28" y="139" fill="{MUTED}" font-family="Arial,sans-serif" font-size="10">Wed</text>
  <text x="28" y="187" fill="{MUTED}" font-family="Arial,sans-serif" font-size="10">Fri</text>
  {''.join(cells)}
  <text x="28" y="224" fill="{MUTED}" font-family="Arial,sans-serif" font-size="10">Fewer</text>
  <rect x="76" y="214" width="10" height="10" rx="2" fill="#17140C"/><rect x="92" y="214" width="10" height="10" rx="2" fill="#59451A"/><rect x="108" y="214" width="10" height="10" rx="2" fill="#80632D"/><rect x="124" y="214" width="10" height="10" rx="2" fill="#B8860B"/><rect x="140" y="214" width="10" height="10" rx="2" fill="#F5D77B"/>
  <text x="158" y="224" fill="{MUTED}" font-family="Arial,sans-serif" font-size="10">More</text>
</svg>
"""
    (GENERATED / "activity-graph.svg").write_text(content, encoding="utf-8")


def markdown_text(value: str) -> str:
    escaped = html.escape(value, quote=False).replace("|", "&#124;")
    escaped = re.sub(r"([\\`*_{}\[\]()!#+>-])", r"\\\1", escaped)
    return " ".join(escaped.split())


def update_readme(repos: list[dict[str, Any]]) -> None:
    latest = sorted(
        repos,
        key=lambda repo: repo.get("pushed_at") or repo.get("updated_at") or "",
        reverse=True,
    )
    lines = []
    for repo in latest[:5]:
        name = markdown_text(repo["name"])
        url = repo["html_url"]
        if not url.startswith(f"https://github.com/{USERNAME}/"):
            raise RuntimeError(f"Unexpected public repository URL for {repo['name']}: {url}")
        description = markdown_text(repo.get("description") or "Public repository")
        lines.append(f"- [{name}]({url}) — {description}")
    markers = {
        "STATS": "![GitHub statistics: commits, stars, pull requests, issues, top languages and contribution streak](assets/generated/stats.svg)",
        "ACTIVITY": "![GitHub contribution activity graph for the last 365 days](assets/generated/activity-graph.svg)",
        "CITY": "![Isometric 3D contribution city rendered from Monika Senthilkumar's GitHub contribution data](assets/generated/contribution-city.svg)",
        "PROJECTS": "\n".join(lines),
    }
    content = README.read_text(encoding="utf-8")
    for name, replacement in markers.items():
        start_marker = f"<!-- {name}:START -->"
        end_marker = f"<!-- {name}:END -->"
        if content.count(start_marker) != 1 or content.count(end_marker) != 1:
            raise RuntimeError(f"README must contain exactly one {start_marker} and {end_marker}.")
        before, remainder = content.split(start_marker, 1)
        _, after = remainder.split(end_marker, 1)
        content = f"{before}{start_marker}\n{replacement}\n{end_marker}{after}"
    README.write_text(content, encoding="utf-8")


def main() -> int:
    token = os.environ.get("GH_TOKEN")
    if not token:
        raise RuntimeError("GH_TOKEN is required to refresh profile data.")
    GENERATED.mkdir(parents=True, exist_ok=True)
    city_source = ROOT / "profile-3d-contrib" / "profile-night-view.svg"
    if not city_source.is_file():
        raise RuntimeError(f"The contribution city was not generated: {city_source}")
    shutil.copyfile(city_source, GENERATED / "contribution-city.svg")

    repos = fetch_repositories(token)
    now = datetime.now(timezone.utc)
    commit_count = total_commits(token, now)
    year_days, year_total = get_calendar(token, now - timedelta(days=364), now)
    current_streak, best_streak = current_and_best_streak(year_days)
    pull_requests = search_count(f"author:{USERNAME} is:pr", token)
    issues = search_count(f"author:{USERNAME} is:issue", token)

    write_stats(
        repos,
        commit_count,
        pull_requests,
        issues,
        current_streak,
        best_streak,
        token,
    )
    write_activity(year_days, year_total)
    update_readme(repos)
    print(
        f"Refreshed dashboard for {USERNAME}: "
        f"{len(repos)} public repositories, {year_total} contributions in the last year."
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except RuntimeError as exc:
        print(f"profile refresh failed: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
