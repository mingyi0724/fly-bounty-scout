"""Run a real local HTTP check explicitly, outside the offline unittest suite."""

import os
import subprocess
import sys
import tempfile
from pathlib import Path


def main():
    scout = [sys.executable, str(Path(__file__).resolve().parents[1] / "scout.py")]
    port = int(os.environ.get("PORT", "8080"))
    with tempfile.TemporaryDirectory() as work:
        subprocess.run([*scout, "--demo"], cwd=work, stdout=subprocess.DEVNULL, check=True)
        server = subprocess.Popen([*scout, "--serve"], cwd=work, stdout=subprocess.PIPE, text=True)
        try:
            # The CLI prints its URL only after the listening socket is ready.
            if not server.stdout.readline():
                sys.exit("服务未能启动。")
            output = Path(work) / "response"
            for path, expected in [("/", "200"), ("/report.md", "200"), ("/scout.py", "404")]:
                status = subprocess.check_output([
                    "curl", "--disable", "--silent", "--show-error", "--noproxy", "*",
                    "--max-time", "5", "--output", str(output), "--write-out", "%{http_code}",
                    f"http://127.0.0.1:{port}{path}",
                ], text=True)
                print(f"GET {path} → {status}")
                if status != expected:
                    sys.exit(f"预期状态码 {expected}")
                if path == "/" and output.read_bytes().count(b"<li>") != 3:
                    sys.exit("首页未包含 3 条示例悬赏。")
                if path == "/report.md" and output.read_bytes() != (Path(work) / "report.md").read_bytes():
                    sys.exit("下载内容与日报不一致。")
        finally:
            server.stdout.close()
            if server.poll() is None:
                server.terminate()
            server.wait(timeout=5)


if __name__ == "__main__":
    main()
