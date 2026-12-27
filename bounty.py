"""Pure parsing, ranking and Markdown output for GitHub bounty issues."""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Iterable, Mapping


ISSUE_URL = re.compile(
    r"https://github\.com/(?P<repo>[A-Za-z0-9-]+/[A-Za-z0-9_.-]+)/issues/[1-9][0-9]*"
)
EMPTY_MESSAGE = "今天没有找到符合条件的悬赏 issue。"


@dataclass(frozen=True)
class Issue:
    title: str
    repository: str
    url: str
    labels: tuple[str, ...]
    comments: int
    updated_at: datetime


@dataclass(frozen=True)
class RankedIssue:
    issue: Issue
    score: int


def parse_time(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if timestamp.tzinfo is not None:
            return timestamp.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        pass
    return None


def parse_issues(payload: dict) -> list[Issue]:
    """Only accept open issues with canonical GitHub links, never pull requests."""
    issues = []
    for item in payload["items"]:
        if not isinstance(item, dict) or "pull_request" in item or item.get("state") != "open":
            continue
        url = item.get("html_url")
        link = ISSUE_URL.fullmatch(url) if isinstance(url, str) else None
        updated = parse_time(item.get("updated_at"))
        title = item.get("title")
        if not link or not updated or not isinstance(title, str) or not title.strip():
            continue
        labels = []
        raw_labels = item.get("labels")
        for entry in raw_labels if isinstance(raw_labels, list) else []:
            name = entry.get("name") if isinstance(entry, dict) else entry
            if isinstance(name, str) and name.strip():
                labels.append(name.strip())
        comments = item.get("comments")
        issues.append(Issue(
            title=title.strip(),
            repository=link["repo"],
            url=url,
            labels=tuple(labels),
            comments=comments if isinstance(comments, int) and comments > 0 else 0,
            updated_at=updated,
        ))
    return issues


def recent_issues(issues: Iterable[Issue], now: datetime, max_age_days: int) -> list[Issue]:
    cutoff = now - timedelta(days=max_age_days)
    return [issue for issue in issues if issue.updated_at >= cutoff]


def _freshness(timestamp: datetime, now: datetime, days: int) -> float:
    age = (now - timestamp) / timedelta(days=days)
    return max(0.0, min(1.0, 1.0 - age))


def score_issue(issue: Issue, pushed_at: datetime | None, now: datetime, max_age_days: int) -> int:
    recency = 50 * _freshness(issue.updated_at, now, max_age_days)
    activity = 30 * _freshness(pushed_at, now, 30) if pushed_at else 0
    discussion = 2 * min(issue.comments, 10)
    return round(recency + activity + discussion)


def rank_issues(
    issues: Iterable[Issue],
    pushes: Mapping[str, datetime],
    now: datetime,
    max_age_days: int,
) -> list[RankedIssue]:
    ranked = [
        RankedIssue(issue, score_issue(issue, pushes.get(issue.repository), now, max_age_days))
        for issue in issues
    ]
    return sorted(ranked, key=lambda row: (
        -row.score, -row.issue.updated_at.timestamp(), row.issue.url
    ))


def _cell(text: str) -> str:
    # Keep user-controlled text in a single literal table cell.
    text = html.escape(" ".join(text.split()), quote=False).replace("|", "&#124;")
    return re.sub(r"([\\`*_\[\]~])", r"\\\1", text)


def render_markdown(
    ranked: list[RankedIssue],
    now: datetime,
    max_age_days: int,
    notices: Iterable[str] = (),
) -> str:
    utc = now.astimezone(timezone.utc)
    repos = {row.issue.repository for row in ranked}
    lines = [
        f"# Bounty Scout · {utc:%Y-%m-%d}",
        "",
        f"{utc:%H:%M} UTC · 近 {max_age_days} 天更新 · {len(ranked)} 条悬赏 · {len(repos)} 个仓库",
        "",
    ]
    for notice in notices:
        lines.extend([f"> {_cell(notice)}", ""])
    if not ranked:
        lines.append(EMPTY_MESSAGE)
    else:
        lines.extend([
            "| 排名 | Issue | 仓库 | 分数 | 评论 | 更新时间 (UTC) | 标签 |",
            "| ---: | --- | --- | ---: | ---: | --- | --- |",
        ])
        for index, row in enumerate(ranked, 1):
            issue = row.issue
            labels = " · ".join(map(_cell, issue.labels)) or "—"
            lines.append(
                f"| {index} | [{_cell(issue.title)}]({issue.url}) | {issue.repository} "
                f"| {row.score} | {issue.comments} | {issue.updated_at:%Y-%m-%d} | {labels} |"
            )
    return "\n".join(lines) + "\n"
