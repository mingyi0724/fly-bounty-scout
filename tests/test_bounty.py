import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from bounty import (
    Issue,
    parse_issues,
    rank_issues,
    recent_issues,
    render_markdown,
    score_issue,
)
from web import render_page


NOW = datetime(2026, 12, 20, 9, tzinfo=timezone.utc)
URL = "https://github.com/scout-demo/orbit/issues/41"
ISSUE = Issue("Handle retries", "scout-demo/orbit", URL, ("bounty", "bug"), 5, NOW)


class ParsingTests(unittest.TestCase):
    def test_github_fields_and_utc_conversion(self):
        item = {
            "title": ISSUE.title,
            "state": "open",
            "html_url": URL,
            "comments": 5,
            "updated_at": "2026-12-20T11:00:00+02:00",
            "labels": [{"name": "bounty"}, "bug", None],
        }
        self.assertEqual(parse_issues({"items": [item]}), [ISSUE])

    def test_skip_closed_pr_malformed_and_external_links(self):
        base = dict(title="Fix", state="open", html_url=URL, updated_at="2026-12-20T09:00:00Z")
        payload = {"items": [
            None, {}, dict(base, state="closed"), dict(base, pull_request={}),
            dict(base, updated_at="yesterday"), dict(base, html_url="https://example.org/a/b/issues/1"),
            dict(base, comments=None, labels=None),
        ]}
        self.assertEqual(parse_issues(payload), [replace(ISSUE, title="Fix", comments=0, labels=())])


class RankingTests(unittest.TestCase):
    def test_inclusive_age_boundary(self):
        cutoff = NOW - timedelta(days=30)
        boundary = replace(ISSUE, updated_at=cutoff)
        too_old = replace(ISSUE, updated_at=cutoff - timedelta(seconds=1), comments=999)
        self.assertEqual(recent_issues([boundary, too_old], NOW, 30), [boundary])
        self.assertEqual(recent_issues([boundary], NOW, 7), [])

    def test_score_components_saturation_and_missing_activity(self):
        self.assertEqual(score_issue(ISSUE, NOW, NOW, 30), 90)
        self.assertEqual(score_issue(ISSUE, None, NOW, 30), 60)
        earlier = NOW - timedelta(days=15)
        self.assertEqual(score_issue(replace(ISSUE, updated_at=earlier), earlier, NOW, 30), 50)
        self.assertEqual(score_issue(replace(ISSUE, comments=999), NOW, NOW, 30), 100)
        self.assertEqual(score_issue(ISSUE, NOW + timedelta(hours=1), NOW, 30), 90)

    def test_ranking_weights_and_tie_breakers(self):
        older = replace(ISSUE, updated_at=NOW - timedelta(days=6), comments=10)
        less_discussed = replace(ISSUE, comments=0)
        idle = replace(ISSUE, repository="scout-demo/atlas", comments=10)
        newest = replace(ISSUE, url=URL + "0")
        rows = rank_issues(
            [older, idle, newest, less_discussed, ISSUE],
            {"scout-demo/orbit": NOW, "scout-demo/atlas": NOW - timedelta(days=50)},
            NOW, 30,
        )
        self.assertEqual([r.issue for r in rows], [ISSUE, newest, older, less_discussed, idle])
        self.assertEqual([r.score for r in rows], [90, 90, 90, 80, 70])


class ReportTests(unittest.TestCase):
    def test_markdown_and_dashboard(self):
        rows = rank_issues([ISSUE], {ISSUE.repository: NOW}, NOW, 30)
        md = render_markdown(rows, NOW, 30)
        self.assertTrue(md.startswith("# Bounty Scout · 2026-12-20\n"))
        self.assertIn("09:00 UTC · 近 30 天更新 · 1 条悬赏 · 1 个仓库", md)
        self.assertIn(f"| 1 | [Handle retries]({URL}) | scout-demo/orbit | 90 | 5 | 2026-12-20 | bounty · bug |", md)
        page = render_page(md)
        self.assertIn(f'href="{URL}"', page)
        self.assertIn("<strong>90</strong>", page)
        self.assertIn("<span>bug</span>", page)

    def test_empty_results(self):
        md = render_markdown([], NOW, 14)
        self.assertIn("0 条悬赏", md)
        self.assertNotIn("| 排名", md)
        self.assertIn("今天没有找到符合条件的悬赏 issue。", render_page(md))

    def test_text_cannot_add_table_cells_links_or_html(self):
        issue = replace(ISSUE, title="Fix | [x](bad)\n<script>123</script>", labels=("<img>", "a|b"))
        md = render_markdown(rank_issues([issue], {}, NOW, 30), NOW, 30)
        self.assertNotIn("<script>", md)
        self.assertNotIn("[x](bad)", md)
        self.assertEqual(md.splitlines()[-1].count("|"), 8)
        page = render_page(md)
        self.assertNotIn("<img>", page)
        self.assertIn("Fix | [x](bad) &lt;script&gt;123&lt;/script&gt;", page)
        self.assertIn("<span>a|b</span>", page)
        self.assertNotIn('href="javascript:', render_page(md.replace(URL, "javascript:alert(1)")))
