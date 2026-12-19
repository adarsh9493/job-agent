"""Windows tests for the root-level Start Job Agent.bat launcher.

Skipped on non-Windows hosts. Tests copy the batch file and scripts into a temporary directory
whose path contains spaces, verify the server starts through cmd.exe and serves loopback only,
and verify the missing-Python message. No real profile, legacy data, or browser is opened.
"""
from __future__ import annotations

import contextlib
import http.client
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
BATCH = ROOT / "Start Job Agent.bat"
CMD = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "cmd.exe")


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@unittest.skipUnless(os.name == "nt", "Windows batch launcher test")
class LauncherTests(unittest.TestCase):
    def test_batch_file_exists_and_has_windows_semantics(self):
        self.assertTrue(BATCH.is_file(), "Start Job Agent.bat is missing from the repo root")
        raw = BATCH.read_bytes()
        self.assertIn(b"\r\n", raw, "batch file should use Windows CRLF line endings")
        text = raw.decode("ascii")
        for token in (
            "%~dp0",
            "pushd",
            "cd /d",
            "title Job Agent",
            ".venv\\Scripts\\python.exe",
            "py -3 --version",
            "python --version",
            "scripts\\runtime\\ui_server.py",
            "%*",
            "JOB_AGENT_EXIT",
            "pause",
            "exit /b %JOB_AGENT_EXIT%",
        ):
            self.assertIn(token, text, f"launcher missing expected batch semantics: {token}")
        lower = text.lower()
        self.assertNotIn('start ""', lower, "launcher must not open its own browser tab")
        self.assertNotIn("webbrowser", lower, "browser opening belongs to ui_server.py")
        self.assertNotIn("http://", lower, "launcher must not hardcode or open a URL")

    def test_ui_server_opens_browser_once_and_supports_no_browser(self):
        for sub in ("scripts", "scripts/runtime"):
            path = str(ROOT / sub)
            if path not in sys.path:
                sys.path.append(path)
        import ui_server  # noqa: E402

        events = []

        class FakeServer:
            server_address = ("127.0.0.1", 8765)

            def serve_forever(self):
                raise KeyboardInterrupt

            def server_close(self):
                events.append("closed")

        def fake_open(url, new=1):
            events.append(("open", url, new))
            return True

        with mock.patch.object(ui_server, "create_server", lambda **kwargs: FakeServer()), \
                mock.patch.object(ui_server.webbrowser, "open", side_effect=fake_open), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(ui_server.main([]), 0)
            opens = [item for item in events if item != "closed"]
            self.assertEqual(opens, [("open", "http://127.0.0.1:8765", 1)])
            self.assertIn("closed", events)
            events.clear()
            self.assertEqual(ui_server.main(["--no-browser"]), 0)
            self.assertEqual([item for item in events if item != "closed"], [])
            self.assertIn("closed", events)

    def test_missing_python_shows_useful_message(self):
        with tempfile.TemporaryDirectory(prefix="job agent no python ") as temp_dir:
            repo = Path(temp_dir) / "Job Agent Test"
            repo.mkdir()
            shutil.copyfile(BATCH, repo / BATCH.name)
            empty_bin = Path(temp_dir) / "empty-bin"
            empty_bin.mkdir()
            env = os.environ.copy()
            env["PATH"] = str(empty_bin)
            env.pop("JOB_AGENT_PROFILE_DIR", None)
            command = f'"{CMD}" /d /c call "{repo / BATCH.name}"'
            completed = subprocess.run(
                command, cwd=str(repo), env=env, input="\n", capture_output=True,
                text=True, timeout=20, check=False,
            )
            output = (completed.stdout or "") + (completed.stderr or "")
            self.assertNotEqual(completed.returncode, 0)
            self.assertIn("Python was not found", output)
            self.assertFalse((repo / "my_profile").exists())

    def test_launcher_starts_server_from_path_with_spaces(self):
        with tempfile.TemporaryDirectory(prefix="job agent launcher ") as temp_dir:
            repo = Path(temp_dir) / "Job Agent Repo With Spaces"
            repo.mkdir()
            shutil.copyfile(BATCH, repo / BATCH.name)
            shutil.copytree(
                ROOT / "scripts", repo / "scripts",
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
            )
            port = _free_port()
            env = os.environ.copy()
            env.pop("JOB_AGENT_PROFILE_DIR", None)
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            command = f'"{CMD}" /d /c call "{repo / BATCH.name}" --no-browser --port {port}'
            process = subprocess.Popen(
                command, cwd=str(repo), env=env, stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            )
            output = ""
            try:
                deadline = time.time() + 25
                ready = False
                while time.time() < deadline:
                    if process.poll() is not None:
                        break
                    try:
                        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=1)
                        connection.request("GET", "/api/health")
                        response = connection.getresponse()
                        payload = response.read()
                        connection.close()
                        if response.status == 200:
                            ready = True
                            break
                    except OSError:
                        time.sleep(0.15)
                if not ready:
                    if process.poll() is not None and process.stdout:
                        output = process.stdout.read() or ""
                    self.fail(f"launcher did not start the server; output={output!r}")
                self.assertIsNone(process.poll(), "server process should remain running")
                connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                connection.request("GET", "/api/startup")
                response = connection.getresponse()
                startup = json.loads(response.read())
                connection.close()
                self.assertEqual(response.status, 200)
                self.assertEqual(startup["screen"], "onboarding")
                self.assertEqual(startup["step"], "welcome")
                self.assertFalse((repo / "my_profile").exists(),
                                 "launcher/startup must not create profile files")
            finally:
                subprocess.run(
                    [os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                                  "System32", "taskkill.exe"),
                     "/F", "/T", "/PID", str(process.pid)],
                    capture_output=True, text=True, check=False,
                )
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
                if process.stdout:
                    try:
                        output = process.stdout.read() or output
                    finally:
                        process.stdout.close()
                if process.stdin:
                    process.stdin.close()
            self.assertFalse((repo / "my_profile").exists())


if __name__ == "__main__":
    unittest.main()
