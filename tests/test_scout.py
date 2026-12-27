import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch, sentinel
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

import github_api
import scout
import web


NOW = datetime(2026, 12, 20, 9, tzinfo=timezone.utc)


def response(data):
    return io.BytesIO(json.dumps(data).encode("utf-8"))


class ScoutTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.report = Path(directory.name) / "report.md"
        self.enter_patch(patch.object(scout, "REPORT", self.report))
        self.enter_patch(patch.dict(os.environ, {}, clear=True))
        self.open_url = self.enter_patch(patch("github_api.urlopen", side_effect=AssertionError("offline")))

    def enter_patch(self, patcher):
        self.addCleanup(patcher.stop)
        return patcher.start()

    def test_demo_writes_exact_stdout_without_network(self):
        stdout = io.StringIO()
        with redirect_stdout(stdout):
            self.assertEqual(scout.main(["--demo"]), 0)
        self.assertEqual(stdout.getvalue(), self.report.read_text(encoding="utf-8"))
        self.assertIn("3 条悬赏 · 2 个仓库", stdout.getvalue())
        self.assertNotIn("Document the local setup", stdout.getvalue())
        self.open_url.assert_not_called()

    def test_default_command_and_env_query(self):
        os.environ["BOUNTY_QUERY"] = "label:reward"
        self.open_url.side_effect = [response({"items": []})]
        stdout = io.StringIO()
        with redirect_stdout(stdout):
            self.assertEqual(scout.main([]), 0)
        self.assertEqual(stdout.getvalue(), self.report.read_text(encoding="utf-8"))
        request = self.open_url.call_args.args[0]
        self.assertIn("label:reward", parse_qs(urlsplit(request.full_url).query)["q"][0])

    def test_search_failure_preserves_previous_report_and_omits_response(self):
        self.report.write_text("previous", encoding="utf-8")
        self.open_url.side_effect = HTTPError("url", 429, "internal detail", {}, None)
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            self.assertEqual(scout.main([]), 1)
        self.assertIn("HTTP 429", stderr.getvalue())
        self.assertNotIn("internal detail", stderr.getvalue())
        self.assertEqual(self.report.read_text(encoding="utf-8"), "previous")

    def test_serve_port_and_no_implicit_scan(self):
        with patch("web.ThreadingHTTPServer") as server, redirect_stdout(io.StringIO()):
            self.assertEqual(scout.main(["--serve"]), 0)
            self.assertEqual(server.call_args.args[0], ("0.0.0.0", 8080))
            os.environ["PORT"] = "9090"
            self.assertEqual(scout.main(["--serve"]), 0)
            self.assertEqual(server.call_args.args[0], ("0.0.0.0", 9090))
        self.open_url.assert_not_called()

    def test_daily_interval_and_retry(self):
        with patch("scout.run_once", side_effect=[False, True]), patch(
            "scout.time.sleep", side_effect=[None, StopIteration]
        ) as sleep:
            with self.assertRaises(StopIteration):
                scout.refresh_daily(sentinel.args)
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [3600, 86400])

    def test_bind_failure_never_starts_daily_scan(self):
        with patch("web.ThreadingHTTPServer", side_effect=OSError("port busy")), patch(
            "scout.threading.Thread"
        ) as worker, redirect_stderr(io.StringIO()):
            self.assertEqual(scout.main(["--serve", "--daily"]), 1)
        worker.assert_not_called()
        self.assertFalse(self.report.exists())

    def test_failed_file_replace_cleans_up_and_preserves_prior_file(self):
        scout.save_report("before")
        with patch.object(Path, "replace", side_effect=OSError("unavailable")):
            with self.assertRaises(OSError):
                scout.save_report("after")
        self.assertEqual(self.report.read_text(encoding="utf-8"), "before")
        self.assertEqual(list(self.report.parent.iterdir()), [self.report])

    def test_http_status_headers_latest_report_and_restricted_paths(self):
        handler = web.make_handler(self.report)

        def request(path, method="GET"):
            raw = f"{method} {path} HTTP/1.1\r\nHost: localhost\r\n\r\n".encode()
            stream = io.BytesIO()
            connection = Mock()
            connection.makefile.return_value = io.BytesIO(raw)
            connection.sendall.side_effect = stream.write
            handler(connection, ("localhost", 0), None)
            headers, body = stream.getvalue().split(b"\r\n\r\n", 1)
            return headers.decode(), body

        headers, body = request("/")
        self.assertIn("200 OK", headers)
        self.assertIn("等待首次扫描", body.decode())
        self.assertIn("404 Not Found", request("/report.md")[0])
        self.assertIn("404 Not Found", request("/scout.py")[0])
        markdown = scout.build_report("", 30, demo=True)
        scout.save_report(markdown)
        headers, body = request("/?refresh=1")
        self.assertIn("200 OK", headers)
        self.assertIn("Content-Type: text/html; charset=utf-8", headers)
        self.assertIn(f"Content-Length: {len(body)}", headers)
        self.assertEqual(body.count(b"<li>"), 3)
        self.assertEqual(request("/report.md")[1], markdown.encode())
        self.assertEqual(request("/", "HEAD")[1], b"")
        scout.save_report("next report")
        self.assertIn(b"next report", request("/")[1])
