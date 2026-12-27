"""A read-only viewer for the Markdown table emitted by bounty.render_markdown."""

from __future__ import annotations

import html
import re
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from string import Template

from bounty import EMPTY_MESSAGE, ISSUE_URL


PAGE = Template(Path(__file__).with_name("dashboard.html").read_text(encoding="utf-8"))


def _text(cell: str) -> str:
    # Reverse our Markdown cell escaping, then escape for the HTML context.
    return escape(html.unescape(re.sub(r"\\(.)", r"\1", cell)))


def _card(line: str) -> str:
    cells = [cell.strip() for cell in line.strip("|").split("|")]
    if len(cells) != 7:
        return ""
    rank, link, repo, score, comments, updated, labels = cells
    match = re.fullmatch(r"\[(.*)\]\(([^()]*)\)", link)
    if not match or not ISSUE_URL.fullmatch(match[2]) or not re.fullmatch(r"\d{1,3}", score):
        return ""
    title, url = match.groups()
    number = url.rsplit("/", 1)[1]
    tags = "".join(f"<span>{_text(tag)}</span>" for tag in labels.split(" · ") if tag != "—")
    return f"""
      <li>
        <div class="rank">{escape(rank.zfill(2))}</div>
        <div class="info">
          <div class="repo">{escape(repo)} <b>#{number}</b></div>
          <h2><a href="{escape(url)}" rel="noreferrer">{_text(title)}</a></h2>
          <div class="meta">{tags}<small>{escape(comments)} 条评论 · {escape(updated)} 更新</small></div>
        </div>
        <div class="score" aria-label="分数 {score}">
          <strong>{score}</strong> / 100
          <meter min="0" max="100" value="{score}">{score}</meter>
        </div>
      </li>"""


def render_page(markdown: str) -> str:
    lines = markdown.splitlines()
    date = "等待首次扫描"
    summary = "运行 python3 scout.py 生成第一份日报，然后刷新本页。"
    download = notices = content = ""
    if markdown:
        download = '<a class="download" href="/report.md" download>下载 Markdown ↓</a>'
        if len(lines) >= 3 and lines[0].startswith("# Bounty Scout · "):
            date = escape(lines[0].split(" · ", 1)[1])
            summary = escape(lines[2])
            notices = "".join(f"<p>{_text(line[2:])}</p>" for line in lines if line.startswith("> "))
            cards = "".join(_card(line) for line in lines if line.startswith("| "))
            if cards:
                content = f'<ol aria-label="按分数排序的悬赏">{cards}</ol>'
            elif lines[-1] == EMPTY_MESSAGE:
                content = f'<section>{escape(lines[-1])}</section>'
        if not content:
            date, summary, notices = "report.md", "", ""
            content = f"<pre>{escape(markdown)}</pre>"
    return PAGE.substitute(date=date, summary=summary, notices=notices, content=content, download=download)


def make_handler(report: Path) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            path = self.path.partition("?")[0]
            if path not in ("/", "/report.md"):
                self.send_error(404)
                return
            try:
                markdown = report.read_text(encoding="utf-8")
            except FileNotFoundError:
                markdown = ""
            except (OSError, UnicodeError):
                self.send_error(500)
                return
            if path == "/":
                payload = render_page(markdown).encode("utf-8")
                mime = "text/html"
            elif markdown:
                payload = markdown.encode("utf-8")
                mime = "text/markdown"
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", f"{mime}; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(payload)

        def log_message(self, format, *args):
            # Do not log visitors' addresses or query strings.
            pass

    return Handler


def make_server(report: Path, port: int) -> ThreadingHTTPServer:
    return ThreadingHTTPServer(("0.0.0.0", port), make_handler(report))
