"""
Purpose: `slokern dashboard`: start the minimal offline read-only local web dashboard on 127.0.0.1.
Owner: Rajdeep
"""

from __future__ import annotations

import json
import signal
import sys
import webbrowser
from pathlib import Path

from slokern.dashboard.server import create_dashboard_server


def dashboard_command(
    *,
    runs_dir: str | None = None,
    port: int = 8080,
    demo: bool = False,
    no_open: bool = False,
    json_output: bool = False,
) -> int:
    root = Path(runs_dir).expanduser() if runs_dir else Path("runs")
    try:
        server = create_dashboard_server(
            host="127.0.0.1",
            port=port,
            runs_dir=root,
            demo=demo,
        )
    except (ValueError, OSError) as exc:
        msg = f"Failed to start dashboard: {exc}"
        if json_output:
            print(json.dumps({"ok": False, "error": msg}))
        else:
            print(f"[ERROR] {msg}", file=sys.stderr)
        return 4 if isinstance(exc, OSError) else 1

    bound_host, bound_port = server.server_address[:2]
    url = f"http://{bound_host}:{bound_port}"
    mode = "DEMO" if demo else ("MEASURED" if root.exists() else "MISSING")

    if json_output:
        print(json.dumps({
            "ok": True,
            "url": url,
            "bind": "127.0.0.1",
            "mode": mode,
            "runs_dir": str(root),
            "read_only": True,
        }), flush=True)
    else:
        print(f"SLOKern read-only dashboard: {url} (mode: {mode}, runs: {root})", flush=True)
        print("Bound strictly to 127.0.0.1. Press Ctrl+C to stop.", flush=True)

    if not no_open and not json_output:
        try:
            webbrowser.open(url)
        except Exception:
            pass

    def _on_signal(signum, frame):
        raise KeyboardInterrupt

    old_int = signal.signal(signal.SIGINT, _on_signal)
    old_term = signal.signal(signal.SIGTERM, _on_signal)
    try:
        server.serve_forever()
        return 0
    except KeyboardInterrupt:
        if not json_output:
            print("\nStopping dashboard...", flush=True)
        return 130
    finally:
        signal.signal(signal.SIGINT, old_int)
        signal.signal(signal.SIGTERM, old_term)
        server.server_close()
