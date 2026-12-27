"""Small, anonymous GitHub API client used by Bounty Scout.

The deployment gateway is responsible for adding credentials.  This module
therefore deliberately sends no authentication headers of its own.
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import Request, urlopen

from bounty import Issue, parse_issues, parse_time, recent_issues


class GitHubError(Exception):
    """An error while requesting or decoding a GitHub API response."""


class RateLimitError(GitHubError):
    """The API declined a request because its rate limit was exhausted."""


_HEADERS = {
    "Accept": "application/vnd.github+json",
    "User-Agent": "fly-bounty-scout",
    "X-GitHub-Api-Version": "2022-11-28",
}
_DEFAULT_BASE = "https://api.github.com"


def _api_base() -> str:
    """Return and validate the configured API base before any request."""

    configured = os.environ.get("GITHUB_API_BASE")
    if configured is None:
        return _DEFAULT_BASE

    # Checking the original string first also catches whitespace hidden in a
    # URL component and backslashes, which urlsplit otherwise accepts.
    if (
        not configured
        or any(character.isspace() for character in configured)
        or "\\" in configured
    ):
        raise GitHubError("GITHUB_API_BASE 配置无效。")
    try:
        parsed = urlsplit(configured)
        scheme = parsed.scheme.lower()
        hostname = parsed.hostname
        # Accessing .port performs validation and raises for malformed ports.
        port = parsed.port
    except (TypeError, ValueError):
        raise GitHubError("GITHUB_API_BASE 配置无效。") from None

    if (
        not parsed.netloc
        or parsed.query
        or parsed.fragment
        or parsed.username is not None
        or parsed.password is not None
        or hostname is None
        or (port is not None and not 1 <= port <= 65535)
    ):
        raise GitHubError("GITHUB_API_BASE 配置无效。")

    if scheme == "https":
        valid_host = hostname.lower() == "api.github.com"
    elif scheme == "http":
        valid_host = hostname.lower().endswith(".internal") and bool(
            hostname[:-len(".internal")]
        )
    else:
        valid_host = False
    if not valid_host:
        raise GitHubError("GITHUB_API_BASE 配置无效。")

    # Keep an optional gateway path prefix, while ensuring endpoint paths do
    # not accidentally get joined to a path's final slash.
    return configured.rstrip("/")


def _status_message(status: int, rate_limited: bool = False) -> str:
    if status == 401:
        detail = "请检查连接器授权"
    elif status == 403:
        detail = "触发限流，请稍后重试" if rate_limited else "请检查访问权限"
    elif status == 422:
        detail = "请检查搜索条件"
    elif status == 429:
        detail = "触发限流，请稍后重试"
    else:
        detail = "请求失败"
    return f"GitHub API 返回 HTTP {status}，{detail}。"


def _header(headers: Any, name: str) -> str | None:
    """Read a response header from real and lightweight mocked mappings."""

    if headers is None:
        return None
    try:
        value = headers.get(name)
    except AttributeError:
        value = None
    if value is not None:
        return str(value)
    # Most HTTP header mappings are case insensitive.  A plain dict used by a
    # test double may not be, so make that case work as well.
    try:
        for key, candidate in headers.items():
            if str(key).lower() == name.lower():
                return str(candidate)
    except AttributeError:
        pass
    return None


def _is_rate_limited(status: int, headers: Any) -> bool:
    if status == 429:
        return True
    if status != 403:
        return False
    retry_after = _header(headers, "Retry-After")
    remaining = _header(headers, "X-RateLimit-Remaining")
    return retry_after is not None or (remaining is not None and remaining.strip() == "0")


def _request_json(url: str) -> dict[str, Any]:
    request = Request(url, headers=_HEADERS, method="GET")
    try:
        response = urlopen(request, timeout=30)
        try:
            status = getattr(response, "status", None)
            if status is None:
                getcode = getattr(response, "getcode", None)
                status = getcode() if callable(getcode) else 200
            try:
                status = int(status)
            except (TypeError, ValueError):
                status = 200
            headers = getattr(response, "headers", None)
            if status < 200 or status >= 300:
                if _is_rate_limited(status, headers):
                    raise RateLimitError(_status_message(status, rate_limited=True))
                raise GitHubError(_status_message(status))
            raw = response.read()
        finally:
            close = getattr(response, "close", None)
            if callable(close):
                close()
    except HTTPError as exc:
        if _is_rate_limited(exc.code, exc.headers):
            raise RateLimitError(_status_message(exc.code, rate_limited=True)) from None
        raise GitHubError(_status_message(exc.code)) from None
    except (URLError, OSError, TimeoutError) as exc:
        raise GitHubError("无法连接 GitHub API。") from None

    try:
        payload = json.loads(raw.decode("utf-8") if isinstance(raw, bytes) else raw)
    except (UnicodeDecodeError, TypeError, ValueError):
        raise GitHubError("GitHub API 响应不是有效 JSON。") from None
    if not isinstance(payload, dict):
        raise GitHubError("GitHub API 响应格式无效。")
    return payload


def _repo_path(repository: str) -> str:
    return quote(repository, safe="/")


def collect(query: str, now: datetime, max_age_days: int) -> tuple[list[Issue], dict[str, datetime], list[str]]:
    """Fetch recent open issues and their repositories' push timestamps."""

    base = _api_base()
    search_query = urlencode(
        {
            "q": f"is:issue is:open {query}",
            "sort": "updated",
            "order": "desc",
            "per_page": 50,
        }
    )
    search = _request_json(f"{base}/search/issues?{search_query}")
    items = search.get("items")
    if not isinstance(items, list):
        raise GitHubError("GitHub API 搜索响应中的 items 格式无效。")

    notices: list[str] = []
    if search.get("incomplete_results") is True:
        notices.append("GitHub 搜索结果不完整，可能遗漏部分 issue。")
    total_count = search.get("total_count")
    if isinstance(total_count, int) and total_count > len(items):
        notices.append(f"GitHub 搜索共有 {total_count} 条结果，本次仅获取 {len(items)} 条。")

    # parse_issues intentionally handles malformed individual search entries.
    issues = recent_issues(parse_issues(search), now, max_age_days)
    repositories = list(dict.fromkeys(issue.repository for issue in issues))
    pushes: dict[str, datetime] = {}
    failed_repositories = 0
    for repository in repositories:
        try:
            payload = _request_json(f"{base}/repos/{_repo_path(repository)}")
            pushed_at = parse_time(payload.get("pushed_at"))
            if pushed_at is None:
                raise GitHubError("仓库响应中的 pushed_at 格式无效。")
            pushes[repository] = pushed_at
        except RateLimitError:
            notices.append("GitHub API 触发限流，已停止查询其余仓库。")
            break
        except GitHubError:
            failed_repositories += 1

    if failed_repositories:
        notices.append(f"有 {failed_repositories} 个仓库信息获取失败，已跳过。")
    return issues, pushes, notices

