"""
Purpose: Offline, read-only local HTTP server for the SLOKern dashboard (127.0.0.1 + Host allowlist).
Owner: Rajdeep
"""

from __future__ import annotations

import json
import re
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from pathlib import Path
from typing import Any

from slokern import __version__
from slokern.dashboard.loader import (
    _strip_internal,
    build_comparison,
    load_dataset,
    load_run_detail,
)
from slokern.runtime.env import is_loopback_host


ALLOWED_STATIC: dict[str, str] = {
    "index.html": "text/html; charset=utf-8",
    "styles.css": "text/css; charset=utf-8",
    "app.js": "application/javascript; charset=utf-8",
}

SECURITY_HEADERS: dict[str, str] = {
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data:; style-src 'self'; "
        "script-src 'self'; connect-src 'self'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


def is_allowed_host_header(host_header: str | None, port: int | None = None) -> bool:
    """Allow only explicit loopback Host headers to prevent DNS-rebinding attacks."""
    if not host_header:
        return False
    raw = host_header.strip().lower()
    allowed_names = {"127.0.0.1", "localhost", "[::1]"}
    if raw in allowed_names:
        return True
    if port is not None:
        return raw in {f"{name}:{port}" for name in allowed_names}
    for name in allowed_names:
        if raw.startswith(name + ":"):
            suffix = raw[len(name) + 1 :]
            if suffix.isdigit() and 1 <= int(suffix) <= 65535:
                return True
    return False


def _read_static(filename: str) -> bytes:
    return resources.files("slokern.dashboard").joinpath(f"static/{filename}").read_bytes()


def handle_dashboard_request(
    method: str,
    path: str,
    *,
    headers: dict[str, str] | None = None,
    runs_dir: Path,
    demo: bool = False,
    expected_port: int | None = None,
) -> tuple[int, dict[str, str], bytes]:
    """Pure in-process request handler for deterministic unit testing and HTTP serving."""
    req_headers = {k.lower(): v for k, v in (headers or {}).items()}
    host_val = req_headers.get("host")
    if not is_allowed_host_header(host_val, expected_port):
        body = json.dumps({"error": f"Rejected unexpected Host header: {host_val!r}"}).encode("utf-8")
        return 421, {**SECURITY_HEADERS, "Content-Type": "application/json", "Cache-Control": "no-store"}, body

    upper = method.upper()
    if upper not in ("GET", "HEAD"):
        body = json.dumps({"error": "Dashboard is read-only in v0.1.0 (GET/HEAD only)."}).encode("utf-8")
        return 405, {
            **SECURITY_HEADERS,
            "Content-Type": "application/json",
            "Allow": "GET, HEAD",
            "Cache-Control": "no-store",
        }, body

    parsed = urllib.parse.urlsplit(path)
    clean_path = parsed.path

    # Static assets
    if clean_path in ("/", "/index.html"):
        content = _read_static("index.html")
        return 200, {**SECURITY_HEADERS, "Content-Type": ALLOWED_STATIC["index.html"], "Cache-Control": "no-cache"}, b"" if upper == "HEAD" else content

    if clean_path.startswith("/static/"):
        asset = clean_path[len("/static/") :]
        if asset not in ALLOWED_STATIC:
            body = json.dumps({"error": f"Static asset not found: {asset}"}).encode("utf-8")
            return 404, {**SECURITY_HEADERS, "Content-Type": "application/json"}, b"" if upper == "HEAD" else body
        content = _read_static(asset)
        return 200, {**SECURITY_HEADERS, "Content-Type": ALLOWED_STATIC[asset], "Cache-Control": "no-cache"}, b"" if upper == "HEAD" else content

    def _json_resp(payload: Any, status: int = 200) -> tuple[int, dict[str, str], bytes]:
        encoded = json.dumps(payload, allow_nan=False).encode("utf-8")
        return status, {**SECURITY_HEADERS, "Content-Type": "application/json", "Cache-Control": "no-store"}, b"" if upper == "HEAD" else encoded

    # API routes (read-only)
    if clean_path == "/api/overview":
        ds = load_dataset(runs_dir, demo=demo)
        runs = [_strip_internal(r) for r in ds["runs"]]
        latest = runs[-1] if runs else None
        return _json_resp({
            "version": __version__,
            "read_only": True,
            "provenance": ds["provenance"],
            "notice": ds["notice"],
            "slo": ds["slo"],
            "environment": ds["environment"],
            "run_count": len(runs),
            "latest_run": latest,
            "telemetry_status": ds["telemetry_status"],
        })

    if clean_path == "/api/runs":
        ds = load_dataset(runs_dir, demo=demo)
        runs = [_strip_internal(r) for r in ds["runs"]]
        return _json_resp({
            "provenance": ds["provenance"],
            "notice": ds["notice"],
            "runs": runs,
        })

    match_detail = re.match(r"^/api/runs/([^/]+)$", clean_path)
    if match_detail:
        run_id = urllib.parse.unquote(match_detail.group(1))
        if not re.match(r"^[a-zA-Z0-9_.\-]+$", run_id) or ".." in run_id:
            return _json_resp({"error": f"Invalid run_id: {run_id}"}, status=400)
        detail = load_run_detail(runs_dir, run_id, demo=demo)
        if detail is None:
            return _json_resp({"error": f"Run not found: {run_id}"}, status=404)
        return _json_resp(detail)

    if clean_path == "/api/compare":
        ds = load_dataset(runs_dir, demo=demo)
        cmp_data = build_comparison(ds["runs"])
        return _json_resp({
            "provenance": ds["provenance"],
            "slo": ds["slo"],
            **cmp_data,
        })

    if clean_path == "/api/curve":
        ds = load_dataset(runs_dir, demo=demo)
        points = [
            {
                "run_id": r["run_id"],
                "display_name": r.get("display_name") or r["run_id"],
                "profile": r.get("profile"),
                "provenance": r.get("provenance"),
                "offered_rps": r.get("offered_rps"),
                "achieved_rps": r.get("achieved_rps"),
                "ttft_p95_ms": r.get("ttft_p95_ms"),
                "e2e_p95_ms": r.get("e2e_p95_ms"),
                "verdict": r.get("verdict"),
                "reasons": r.get("reasons", []),
            }
            for r in ds["runs"]
            if r.get("offered_rps") is not None
        ]
        return _json_resp({
            "provenance": ds["provenance"],
            "slo": ds["slo"],
            "points": points,
        })

    if clean_path == "/api/telemetry":
        ds = load_dataset(runs_dir, demo=demo)
        return _json_resp({
            "provenance": ds["telemetry_status"],
            "samples": ds["telemetry"],
        })

    return _json_resp({"error": f"Not found: {clean_path}"}, status=404)


def create_dashboard_server(
    *,
    host: str = "127.0.0.1",
    port: int = 8080,
    runs_dir: Path,
    demo: bool = False,
) -> ThreadingHTTPServer:
    if not is_loopback_host(host) or host.strip().lower() != "127.0.0.1":
        raise ValueError(f"Dashboard must bind strictly to 127.0.0.1 (got {host!r}).")

    class _Handler(BaseHTTPRequestHandler):
        def _dispatch(self, method: str) -> None:
            actual_port = self.server.server_address[1]
            status, resp_headers, body = handle_dashboard_request(
                method,
                self.path,
                headers=dict(self.headers.items()),
                runs_dir=runs_dir,
                demo=demo,
                expected_port=actual_port,
            )
            self.send_response(status)
            for k, v in resp_headers.items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if method != "HEAD" and body:
                self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            self._dispatch("GET")

        def do_HEAD(self) -> None:  # noqa: N802
            self._dispatch("HEAD")

        def do_POST(self) -> None:  # noqa: N802
            self._dispatch("POST")

        def do_PUT(self) -> None:  # noqa: N802
            self._dispatch("PUT")

        def do_PATCH(self) -> None:  # noqa: N802
            self._dispatch("PATCH")

        def do_DELETE(self) -> None:  # noqa: N802
            self._dispatch("DELETE")

        def do_OPTIONS(self) -> None:  # noqa: N802
            self._dispatch("OPTIONS")

        def log_message(self, fmt: str, *args: Any) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", port), _Handler)
    server.daemon_threads = True
    return server
