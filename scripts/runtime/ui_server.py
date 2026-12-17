#!/usr/bin/env python
"""Start the local Job Agent graphical UI.

    python scripts/runtime/ui_server.py
    python scripts/runtime/ui_server.py --port 8765
    python scripts/runtime/ui_server.py --profile-dir path/to/profile   # server-side only

Serves the static UI from `scripts/ui/` and a small JSON API backed by the existing
`scripts/services/` layer. Binds loopback by default, rejects cross-origin API requests, never
accepts browser-provided profile paths, and exposes no arbitrary filesystem endpoint.
Open the printed localhost URL in a browser.
"""
from __future__ import annotations

import argparse
import json
import sys
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlsplit

_RUNTIME_DIR = Path(__file__).resolve().parent
_SCRIPTS_DIR = _RUNTIME_DIR.parent
for _entry in (str(_RUNTIME_DIR), str(_SCRIPTS_DIR)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

import profile_paths  # noqa: E402
from services import privacy, ui_api_service  # noqa: E402
import cli_privacy  # noqa: E402

UI_DIR = _SCRIPTS_DIR / "ui"
STATIC_FILES = {
    "index.html": "text/html; charset=utf-8",
    "styles.css": "text/css; charset=utf-8",
    "app.js": "application/javascript; charset=utf-8",
}
MAX_BODY_BYTES = 16 * 1024 * 1024
CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "connect-src 'self'; font-src 'self'; frame-ancestors 'none'; base-uri 'none'; "
    "form-action 'self'"
)


class UIHandler(BaseHTTPRequestHandler):
    server_version = "JobAgentUI/1.0"
    sys_version = ""

    def log_message(self, format, *args):  # noqa: A002
        """Suppress default request logging; never log bodies or profile data."""
        return

    def _base_headers(self, content_type: str, length: int) -> None:
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", CSP)

    def _send_json(self, status: int, payload: dict) -> None:
        root = getattr(self.server, "profile_root", None)
        body = json.dumps(privacy.redact_sensitive(payload, root=root), ensure_ascii=False,
                          separators=(",", ":")).encode("utf-8")
        try:
            self.send_response(status)
            self._base_headers("application/json; charset=utf-8", len(body))
            self.end_headers()
            self.wfile.write(body)
        except (ConnectionError, OSError):
            return

    def _send_error_json(self, status: int, message: str, code: str = "error") -> None:
        self._send_json(status, {"ok": False, "error": message, "code": code})

    def _origin_allowed(self) -> bool:
        origin = self.headers.get("Origin")
        if origin:
            try:
                parsed = urlsplit(origin)
            except ValueError:
                return False
            if parsed.scheme != "http" or parsed.hostname not in ("127.0.0.1", "localhost", "::1"):
                return False
            port = parsed.port or 80
            if port != self.server.server_address[1]:
                return False
        sec_fetch_site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if sec_fetch_site and sec_fetch_site not in ("same-origin", "none"):
            return False
        return True

    def _read_json_body(self):
        length_header = self.headers.get("Content-Length")
        if length_header is None:
            raise ui_api_service.UIError(400, "request body is required", code="missing_body")
        try:
            length = int(length_header)
        except ValueError:
            raise ui_api_service.UIError(400, "invalid content length", code="invalid_body")
        if length < 0:
            raise ui_api_service.UIError(400, "invalid content length", code="invalid_body")
        if length > getattr(self.server, "max_body_bytes", MAX_BODY_BYTES):
            raise ui_api_service.UIError(413, "request body is too large", code="body_too_large")
        raw = self.rfile.read(length) if length else b""
        if not raw:
            return {}
        content_type = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if content_type and content_type != "application/json":
            raise ui_api_service.UIError(415, "content type must be application/json",
                                         code="unsupported_media_type")
        try:
            text = raw.decode("utf-8")
            payload = json.loads(text)
        except (UnicodeDecodeError, ValueError):
            raise ui_api_service.UIError(400, "request body must be valid JSON",
                                         code="invalid_json")
        return payload

    def _serve_static(self) -> None:
        parsed = urlsplit(self.path)
        raw_path = unquote(parsed.path or "/")
        if raw_path in ("", "/"):
            raw_path = "/index.html"
        if "\x00" in raw_path or "\\" in raw_path or any(
                part in ("..", ".") for part in raw_path.split("/") if part):
            self._send_error_json(404, "not found", "not_found")
            return
        relative = raw_path.lstrip("/")
        if relative not in STATIC_FILES:
            self._send_error_json(404, "not found", "not_found")
            return
        candidate = (UI_DIR / relative).resolve()
        try:
            candidate.relative_to(UI_DIR.resolve())
        except ValueError:
            self._send_error_json(404, "not found", "not_found")
            return
        if not candidate.is_file():
            self._send_error_json(404, "not found", "not_found")
            return
        try:
            body = candidate.read_bytes()
        except OSError:
            self._send_error_json(500, "could not read static asset", "static_error")
            return
        try:
            self.send_response(200)
            self._base_headers(STATIC_FILES[relative], len(body))
            self.end_headers()
            self.wfile.write(body)
        except (ConnectionError, OSError):
            return

    def _send_document(self, document: dict, *, download: bool = False) -> None:
        body = document["bytes"]
        name = str(document.get("name", "document.pdf"))
        disposition = "attachment" if download else "inline"
        try:
            self.send_response(200)
            self.send_header("Content-Type", document.get("content_type", "application/pdf"))
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header(
                "Content-Disposition",
                f"{disposition}; filename=\"document.pdf\"; filename*=UTF-8''{quote(name)}",
            )
            self.end_headers()
            self.wfile.write(body)
        except (ConnectionError, OSError):
            return

    def _serve_document(self, parsed) -> None:
        segments = [unquote(part) for part in parsed.path.split("/") if part]
        if not (len(segments) == 5 and segments[0] == "api" and segments[1] == "opportunities"
                and segments[3] == "documents"):
            self._send_error_json(404, "not found", "not_found")
            return
        key, name = segments[2], segments[4]
        query = parse_qs(parsed.query)
        download = str(query.get("download", ["0"])[0]).strip().lower() in ("1", "true", "yes")
        try:
            document = ui_api_service.read_generated_document(
                key, name, root=getattr(self.server, "profile_root", None)
            )
        except ui_api_service.UIError as error:
            self._send_error_json(error.status, error.message, error.code)
            return
        self._send_document(document, download=download)

    def _handle_api(self, method: str) -> None:
        if method != "GET" and not self._origin_allowed():
            self._send_error_json(403, "cross-origin request rejected", "origin_forbidden")
            return
        payload = None
        if method in ("POST", "PUT", "DELETE"):
            try:
                payload = self._read_json_body()
            except ui_api_service.UIError as error:
                self._send_error_json(error.status, error.message, error.code)
                return
        status, response = ui_api_service.dispatch(
            method,
            self.path,
            payload,
            root=getattr(self.server, "profile_root", None),
            max_upload_bytes=getattr(self.server, "max_upload_bytes",
                                     ui_api_service.MAX_UPLOAD_BYTES),
        )
        self._send_json(status, response)

    def do_GET(self):  # noqa: N802
        parsed = urlsplit(self.path)
        if parsed.path.startswith("/api/") and "/documents/" in parsed.path:
            self._serve_document(parsed)
        elif parsed.path.startswith("/api/"):
            self._handle_api("GET")
        else:
            self._serve_static()

    def do_POST(self):  # noqa: N802
        if urlsplit(self.path).path.startswith("/api/"):
            self._handle_api("POST")
        else:
            self._send_error_json(404, "not found", "not_found")

    def do_PUT(self):  # noqa: N802
        if urlsplit(self.path).path.startswith("/api/"):
            self._handle_api("PUT")
        else:
            self._send_error_json(404, "not found", "not_found")

    def do_DELETE(self):  # noqa: N802
        if urlsplit(self.path).path.startswith("/api/"):
            self._handle_api("DELETE")
        else:
            self._send_error_json(404, "not found", "not_found")

    def do_OPTIONS(self):  # noqa: N802
        self._send_error_json(405, "method not allowed", "method_not_allowed")


def create_server(root=None, host: str = "127.0.0.1", port: int = 8765):
    """Create the local UI server without starting it (used by tests and main)."""
    if host not in ("127.0.0.1", "localhost"):
        raise ValueError("the local UI only binds loopback (127.0.0.1 or localhost)")
    resolved_root = Path(root) if root is not None else profile_paths.profile_root()
    server = ThreadingHTTPServer((host, port), UIHandler)
    server.profile_root = resolved_root
    server.max_body_bytes = MAX_BODY_BYTES
    server.max_upload_bytes = ui_api_service.MAX_UPLOAD_BYTES
    return server


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--host", default="127.0.0.1",
                        help="loopback host (default 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8765,
                        help="local port (default 8765; use 0 for an automatic port)")
    parser.add_argument("--profile-dir", default=None,
                        help="server-side profile root override; the browser cannot set this")
    parser.add_argument("--no-browser", action="store_true",
                        help="do not open the default browser automatically")
    args = parser.parse_args(argv)
    try:
        server = create_server(root=args.profile_dir, host=args.host, port=args.port)
    except (OSError, ValueError) as error:
        safe_error = privacy.redact_text(
            str(error), root=cli_privacy.redaction_root(args.profile_dir)
        )
        print(f"Could not start Job Agent UI: {safe_error}", file=sys.stderr)
        return 1
    host, port = server.server_address[:2]
    url = f"http://{host}:{port}"
    print(f"Job Agent UI is running at {url}", flush=True)
    print("Press Ctrl+C to stop.", flush=True)
    if not args.no_browser:
        try:
            opened = webbrowser.open(url, new=1)
        except Exception:
            opened = False
        if opened:
            print("Opened your default browser.", flush=True)
        else:
            print(f"Could not open a browser automatically; open {url} manually.", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(cli_privacy.run_safely(main))
