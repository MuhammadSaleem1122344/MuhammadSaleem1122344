#!/usr/bin/env python3
"""
Automated Daily GitHub Profile Metrics & Visitor Tracker.
Fetches live GitHub contribution calendar, repository stats, and profile view snapshots,
then updates the README.md section between <!--START_SECTION:daily-stats--> and <!--END_SECTION:daily-stats-->.
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

USERNAME = os.getenv("GITHUB_REPOSITORY_OWNER", "MuhammadSaleem1122344")
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN", "")
ROOT = Path(__file__).resolve().parent.parent
README_PATH = ROOT / "README.md"
STATS_DIR = ROOT / "stats"
VISITOR_LOG_PATH = STATS_DIR / "visitor_log.json"

START_MARKER = "<!--START_SECTION:daily-stats-->"
END_MARKER = "<!--END_SECTION:daily-stats-->"


def http_json(url: str, method: str = "GET", body: dict | None = None) -> dict | list | None:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": f"{USERNAME}-profile-metrics-bot",
    }
    if GITHUB_TOKEN:
        headers["Authorization"] = f"Bearer {GITHUB_TOKEN}"
    data = json.dumps(body).encode("utf-8") if body is not None else None
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        print(f"Warning: HTTP request failed for {url}: {exc}")
        return None


def fetch_komarev_views() -> int | None:
    url = f"https://komarev.com/ghpvc/?username={USERNAME}"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            svg = resp.read().decode("utf-8", errors="ignore")
        # Extract numeric text elements from the SVG badge; the last integer is the counter value.
        nums = re.findall(r">(\d[\d,]*)<", svg)
        if nums:
            return int(nums[-1].replace(",", ""))
    except Exception as exc:
        print(f"Warning: Failed to fetch komarev views: {exc}")
    return None


def fetch_graphql_contributions() -> dict | None:
    if not GITHUB_TOKEN:
        return None
    query = """
    query($login: String!) {
      user(login: $login) {
        followers { totalCount }
        following { totalCount }
        contributionsCollection {
          totalCommitContributions
          totalPullRequestContributions
          totalIssueContributions
          totalRepositoryContributions
          restrictedContributionsCount
          contributionCalendar {
            totalContributions
            weeks {
              contributionDays {
                contributionCount
                date
                weekday
              }
            }
          }
        }
      }
    }
    """
    resp = http_json(
        "https://api.github.com/graphql",
        method="POST",
        body={"query": query, "variables": {"login": USERNAME}},
    )
    if isinstance(resp, dict) and "data" in resp and resp["data"] and resp["data"].get("user"):
        return resp["data"]["user"]
    return None


def fetch_repo_summary() -> dict:
    repos = http_json(f"https://api.github.com/users/{USERNAME}/repos?per_page=100&type=owner")
    if not isinstance(repos, list):
        return {"public_repos": 0, "total_stars": 0, "total_forks": 0, "top_languages": []}
    non_fork = [r for r in repos if not r.get("fork")]
    stars = sum(int(r.get("stargazers_count", 0)) for r in repos)
    forks = sum(int(r.get("forks_count", 0)) for r in repos)
    lang_counts: dict[str, int] = {}
    for r in non_fork:
        lang = r.get("language")
        if lang:
            lang_counts[lang] = lang_counts.get(lang, 0) + 1
    top_langs = sorted(lang_counts.items(), key=lambda x: x[1], reverse=True)[:6]
    return {
        "public_repos": len(repos),
        "total_stars": stars,
        "total_forks": forks,
        "top_languages": top_langs,
    }


def compute_streaks(days: list[dict]) -> tuple[int, int]:
    """Computes (current_streak, longest_streak) from chronological contribution days."""
    if not days:
        return 0, 0
    longest = 0
    running = 0
    for d in days:
        if d["contributionCount"] > 0:
            running += 1
            if running > longest:
                longest = running
        else:
            running = 0

    # Current streak: allow today to be 0 if yesterday was active (so streak isn't prematurely broken mid-day)
    current = 0
    idx = len(days) - 1
    if idx >= 0 and days[idx]["contributionCount"] == 0:
        idx -= 1
    while idx >= 0 and days[idx]["contributionCount"] > 0:
        current += 1
        idx -= 1
    return current, longest


def update_visitor_history(today_str: str, current_total: int | None) -> dict:
    STATS_DIR.mkdir(parents=True, exist_ok=True)
    history: dict[str, int] = {}
    if VISITOR_LOG_PATH.exists():
        try:
            history = json.loads(VISITOR_LOG_PATH.read_text(encoding="utf-8"))
        except Exception:
            history = {}

    if current_total is not None:
        # Never decrease stored counter
        prev_val = history.get(today_str, 0)
        history[today_str] = max(prev_val, current_total)
        # Keep last 90 days
        keys = sorted(history.keys())[-90:]
        history = {k: history[k] for k in keys}
        VISITOR_LOG_PATH.write_text(json.dumps(history, indent=2) + "\n", encoding="utf-8")

    sorted_dates = sorted(history.keys())
    latest_total = history[sorted_dates[-1]] if sorted_dates else (current_total or 0)
    daily_deltas: list[tuple[str, int, int]] = []
    for i, dt in enumerate(sorted_dates):
        total = history[dt]
        delta = max(0, total - history[sorted_dates[i - 1]]) if i > 0 else 0
        daily_deltas.append((dt, total, delta))

    today_delta = daily_deltas[-1][2] if len(daily_deltas) >= 2 else 0
    recent_7 = daily_deltas[-7:]
    avg_7 = round(sum(x[2] for x in recent_7) / max(1, len(recent_7) - (1 if len(daily_deltas) == len(recent_7) else 0)), 1) if len(daily_deltas) > 1 else 0.0

    return {
        "total_views": latest_total,
        "today_delta": today_delta,
        "avg_daily_7d": avg_7,
        "recent_7": recent_7,
    }


def make_bar(count: int, max_count: int, width: int = 16) -> str:
    if max_count <= 0 or count <= 0:
        return "░" * width
    filled = max(1, round((count / max_count) * width))
    return ("█" * filled) + ("░" * (width - filled))


def build_section(now_pkt: datetime) -> str:
    today_str = now_pkt.strftime("%Y-%m-%d")
    user_data = fetch_graphql_contributions()
    repo_summary = fetch_repo_summary()
    total_views_raw = fetch_komarev_views()
    visitor_stats = update_visitor_history(today_str, total_views_raw)

    lines: list[str] = []
    lines.append(f"### 📅 Daily Work & Profile Visitor Report *(Auto-Updated: `{now_pkt.strftime('%Y-%m-%d %H:%M PKT')}`)*")
    lines.append("")

    if user_data:
        cc = user_data["contributionsCollection"]
        cal = cc["contributionCalendar"]
        all_days = [day for week in cal["weeks"] for day in week["contributionDays"]]
        all_days.sort(key=lambda d: d["date"])

        total_year = cal["totalContributions"]
        today_count = next((d["contributionCount"] for d in all_days if d["date"] == today_str), all_days[-1]["contributionCount"] if all_days else 0)
        last_7_days = all_days[-7:]
        last_30_days = all_days[-30:]
        sum_7d = sum(d["contributionCount"] for d in last_7_days)
        sum_30d = sum(d["contributionCount"] for d in last_30_days)
        active_30d = sum(1 for d in last_30_days if d["contributionCount"] > 0)
        active_year = sum(1 for d in all_days if d["contributionCount"] > 0)
        cur_streak, long_streak = compute_streaks(all_days)
        avg_per_active = round(total_year / active_year, 2) if active_year else 0.0

        lines.append("| Metric | Value | Details |")
        lines.append("| :--- | :---: | :--- |")
        lines.append(f"| 👁️ **Profile Visitors (Total / Today)** | **`{visitor_stats['total_views']}`** / **`+{visitor_stats['today_delta']}`** | 7-day avg: `{visitor_stats['avg_daily_7d']}` views/day |")
        lines.append(f"| ⚡ **Today's Contributions** | **`{today_count}`** | Commits, PRs, Issues & Repos today (`{today_str}`) |")
        lines.append(f"| 🗓️ **Last 7 Days / Last 30 Days** | **`{sum_7d}`** / **`{sum_30d}`** | Active on **`{active_30d}/30`** days this month |")
        lines.append(f"| 🏆 **Yearly Contributions (365d)** | **`{total_year}`** | Active **`{active_year}`** days • Avg **`{avg_per_active}`**/active day |")
        lines.append(f"| 🔥 **Coding Streak (Current / Best)** | **`{cur_streak}d`** / **`{long_streak}d`** | Commits: `{cc['totalCommitContributions']}` • PRs: `{cc['totalPullRequestContributions']}` • Repos: `{repo_summary['public_repos']}` |")
        lines.append("")
        lines.append("#### 📆 Last 7 Days — Daily Work Activity")
        lines.append("")
        lines.append("```text")
        max_c = max((d["contributionCount"] for d in last_7_days), default=1)
        for d in last_7_days:
            dt_obj = datetime.strptime(d["date"], "%Y-%m-%d")
            day_name = dt_obj.strftime("%a %b %d")
            cnt = d["contributionCount"]
            bar = make_bar(cnt, max_c, 20)
            lines.append(f"{day_name}  {bar}  {cnt} contributions")
        lines.append("```")
    else:
        lines.append("| Metric | Value |")
        lines.append("| :--- | :---: |")
        lines.append(f"| 👁️ **Profile Visitors (Total / Today)** | **`{visitor_stats['total_views']}`** / **`+{visitor_stats['today_delta']}`** |")
        lines.append(f"| 📦 **Public Repositories / Stars** | **`{repo_summary['public_repos']}`** / **`{repo_summary['total_stars']}`** |")

    if visitor_stats["recent_7"]:
        lines.append("")
        lines.append("<details>")
        lines.append("<summary>📈 Daily Profile Visitor Snapshot Log (Last 7 Days)</summary>")
        lines.append("")
        lines.append("| Date | Total Views | Daily Change |")
        lines.append("| :--- | :---: | :---: |")
        for dt, tot, delta in reversed(visitor_stats["recent_7"]):
            lines.append(f"| `{dt}` | `{tot}` | `+{delta}` |")
        lines.append("")
        lines.append("</details>")

    return "\n".join(lines)


def main() -> None:
    if not README_PATH.exists():
        raise FileNotFoundError(f"README not found at {README_PATH}")

    pkt_tz = timezone(timedelta(hours=5))
    now_pkt = datetime.now(pkt_tz)
    section = build_section(now_pkt)

    content = README_PATH.read_text(encoding="utf-8")
    pattern = re.compile(
        rf"{re.escape(START_MARKER)}.*?{re.escape(END_MARKER)}",
        re.DOTALL,
    )
    replacement = f"{START_MARKER}\n{section}\n{END_MARKER}"
    if pattern.search(content):
        new_content = pattern.sub(replacement, content)
    else:
        new_content = content.rstrip() + "\n\n" + replacement + "\n"

    README_PATH.write_text(new_content, encoding="utf-8")
    print("Successfully updated README.md daily metrics.")


if __name__ == "__main__":
    main()
