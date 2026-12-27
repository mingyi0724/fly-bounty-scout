import json
import unittest
from datetime import datetime, timezone
from email.message import Message
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

import github_api


NOW = datetime(2026, 12, 27, 12, tzinfo=timezone.utc)


def issue(repository: str, number: int = 1) -> dict:
    return {
        "title": f"Bounty {number}",
        "html_url": f"https://github.com/{repository}/issues/{number}",
        "state": "open",
        "updated_at": "2026-12-27T10:00:00Z",
        "labels": [],
        "comments": 1,
    }


class Response:
    def __init__(self, payload, status=200, headers=None):
        self.status = status
        self.headers = headers or Message()
        self._body = json.dumps(payload).encode()

    def read(self):
        return self._body

    def close(self):
        pass


class GitHubApiTests(unittest.TestCase):
    def test_anonymous_search_url_parameters_and_headers(self):
        requests = []
        payload = {"total_count": 1, "items": [issue("octo/one")]}

        def open_url(request, timeout):
            requests.append((request, timeout))
            if "/search/issues?" in request.full_url:
                return Response(payload)
            return Response({"pushed_at": "2026-12-26T10:00:00Z"})

        with patch.dict("os.environ", {}, clear=True), patch(
            "github_api.urlopen", side_effect=open_url
        ):
            issues, pushes, notices = github_api.collect("label:bounty", NOW, 30)

        self.assertEqual(len(issues), 1)
        self.assertEqual(set(pushes), {"octo/one"})
        self.assertEqual(notices, [])
        request, timeout = requests[0]
        parsed = urlsplit(request.full_url)
        params = parse_qs(parsed.query)
        self.assertEqual(parsed.path, "/search/issues")
        self.assertEqual(params["q"], ["is:issue is:open label:bounty"])
        self.assertEqual(params["sort"], ["updated"])
        self.assertEqual(params["order"], ["desc"])
        self.assertEqual(params["per_page"], ["50"])
        self.assertEqual(timeout, 30)
        self.assertEqual(request.get_header("Accept"), "application/vnd.github+json")
        self.assertEqual(request.get_header("User-agent"), "fly-bounty-scout")
        self.assertEqual(request.get_header("X-github-api-version"), "2022-11-28")
        self.assertIsNone(request.get_header("Authorization"))

    def test_gateway_base_preserves_path_prefix(self):
        requests = []
        payload = {"items": [issue("octo/one")]}

        def open_url(request, timeout):
            requests.append(request.full_url)
            return Response(payload if "/search/" in request.full_url else {"pushed_at": "2026-12-26T10:00:00Z"})

        with patch.dict(
            "os.environ", {"GITHUB_API_BASE": "http://gateway.internal/github/"}, clear=True
        ), patch("github_api.urlopen", side_effect=open_url):
            github_api.collect("", NOW, 30)

        self.assertEqual(
            urlsplit(requests[0]).path,
            "/github/search/issues",
        )
        self.assertEqual(urlsplit(requests[1]).path, "/github/repos/octo/one")

    def test_invalid_base_rejected_without_request(self):
        invalid = (
            "",
            "https://evil.example",
            "https://api.github.com?token=x",
            "https://user@api.github.com",
            "http://.internal",
            "http://gateway.internal:99999",
            "https://api.github.com\\bad",
            "https://api.github.com/path with space",
        )
        for value in invalid:
            with self.subTest(value=value), patch.dict(
                "os.environ", {"GITHUB_API_BASE": value}, clear=True
            ), patch("github_api.urlopen") as open_url:
                with self.assertRaises(github_api.GitHubError) as caught:
                    github_api.collect("", NOW, 30)
                self.assertIn("GITHUB_API_BASE", str(caught.exception))
                open_url.assert_not_called()

    def test_rate_limit_stops_remaining_repositories(self):
        requests = []
        payload = {"items": [issue("octo/one", 1), issue("octo/two", 2), issue("octo/three", 3)]}
        headers = Message()
        headers["X-RateLimit-Remaining"] = "0"

        def open_url(request, timeout):
            requests.append(request.full_url)
            if "/search/" in request.full_url:
                return Response(payload)
            if "/repos/octo/one" in request.full_url:
                return Response({"pushed_at": "2026-12-26T10:00:00Z"})
            raise HTTPError(request.full_url, 403, "forbidden", headers, None)

        with patch.dict("os.environ", {}, clear=True), patch(
            "github_api.urlopen", side_effect=open_url
        ):
            issues, pushes, notices = github_api.collect("", NOW, 30)

        self.assertEqual(len(issues), 3)
        self.assertEqual(set(pushes), {"octo/one"})
        self.assertTrue(any("限流" in notice for notice in notices))
        self.assertFalse(any("octo/three" in url for url in requests))

    def test_failed_repository_is_skipped_and_counted(self):
        payload = {"items": [issue("octo/one", 1), issue("octo/two", 2)]}

        def open_url(request, timeout):
            if "/search/" in request.full_url:
                return Response(payload)
            if "/repos/octo/one" in request.full_url:
                raise HTTPError(request.full_url, 500, "error", Message(), None)
            return Response({"pushed_at": "2026-12-26T10:00:00Z"})

        with patch.dict("os.environ", {}, clear=True), patch(
            "github_api.urlopen", side_effect=open_url
        ):
            issues, pushes, notices = github_api.collect("", NOW, 30)

        self.assertEqual(len(issues), 2)
        self.assertEqual(set(pushes), {"octo/two"})
        self.assertTrue(any("1 个仓库" in notice for notice in notices))

    def test_bad_search_response_raises(self):
        with patch.dict("os.environ", {}, clear=True), patch(
            "github_api.urlopen", return_value=Response({"items": {}})
        ):
            with self.assertRaises(github_api.GitHubError):
                github_api.collect("", NOW, 30)


if __name__ == "__main__":
    unittest.main()

