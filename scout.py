"""Generate a bounty digest, or serve the latest digest from this directory."""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from bounty import parse_issues, parse_time, rank_issues, recent_issues, render_markdown
from github_api import GitHubError, collect
from web import make_server

REPORT = Path("report.md")
DEMO = Path(__file__).with_name("examples") / "demo.json"


def build_report(query: str, max_age_days: int, demo: bool = False) -> str:
    if demo:
        fixture = json.loads(DEMO.read_text(encoding="utf-8"))
        now = parse_time(fixture["now"])
        issues = recent_issues(parse_issues(fixture), now, max_age_days)
        pushes = {
            name: parse_time(repo["pushed_at"])
            for name, repo in fixture["repositories"].items()
        }
        notices = ["离线示例，仓库和 issue 均为虚构。"]
    else:
        now = datetime.now(timezone.utc)
        issues, pushes, notices = collect(query, now, max_age_days)
    ranked = rank_issues(issues, pushes, now, max_age_days)
    return render_markdown(ranked, now, max_age_days, notices)


def save_report(markdown: str) -> None:
    # Readers should see either the previous report or a complete new one.
    output = tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=REPORT.parent, prefix=".scout-", delete=False
    )
    temporary = Path(output.name)
    try:
        with output:
            output.write(markdown)
        temporary.replace(REPORT)
    finally:
        temporary.unlink(missing_ok=True)


def run_once(args: argparse.Namespace) -> bool:
    try:
        markdown = build_report(args.query, args.max_age_days, args.demo)
        save_report(markdown)
    except (GitHubError, OSError, ValueError) as exc:
        print(f"生成日报失败，{exc}", file=sys.stderr)
        return False
    if not args.serve:
        sys.stdout.write(markdown)
    return True


def refresh_daily(args: argparse.Namespace) -> None:
    while True:
        success = run_once(args)
        time.sleep(86400 if success else 3600)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Bounty Scout · GitHub 悬赏日报")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--serve", action="store_true", help="展示当前目录的 report.md")
    mode.add_argument("--demo", action="store_true", help="用内置离线样例生成日报")
    parser.add_argument("--daily", action="store_true", help="配合 --serve 启动时立即扫描，此后每 24 小时刷新")
    parser.add_argument(
        "--query", default=os.environ.get("BOUNTY_QUERY", "is:public label:bounty"),
        help="GitHub 搜索条件，默认 is:public label:bounty，自动附加 is:issue is:open",
    )
    parser.add_argument("--max-age-days", type=int, default=30, help="保留最近多少天内更新的 issue，默认 30")
    args = parser.parse_args(argv)
    if not 1 <= args.max_age_days <= 36500:
        parser.error("--max-age-days 应在 1 到 36500 之间")
    if args.daily and not args.serve:
        parser.error("--daily 需要配合 --serve 使用")
    if not args.serve:
        return 0 if run_once(args) else 1

    try:
        port = int(os.environ.get("PORT", "8080"))
        if not 1 <= port <= 65535:
            raise ValueError
    except ValueError:
        parser.error("PORT 应为 1 到 65535 之间的整数")
    try:
        with make_server(REPORT, port) as server:
            if args.daily:
                threading.Thread(target=refresh_daily, args=(args,), daemon=True).start()
            print(f"Bounty Scout · http://localhost:{port}", flush=True)
            server.serve_forever()
    except KeyboardInterrupt:
        pass
    except OSError as exc:
        print(f"网页服务启动失败，{exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
