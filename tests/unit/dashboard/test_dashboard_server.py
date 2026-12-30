"""
Purpose: Tests for offline, read-only local web dashboard server, Host-header validation, and loader.
Owner: Rajdeep
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path
from threading import Thread

import pytest

from slokern.dashboard.server import (
    create_dashboard_server,
    handle_dashboard_request,
    is_allowed_host_header,
)


def _write_fake_measured_run(root: Path, arm_name: str, preset: str, rate: float, ttft_ms: float, e2e_ms: float, include_host: bool = True) -> None:
    arm = root / arm_name
    trial = arm / "trial0"
    trial.mkdir(parents=True)
    policy = {
        "name": "test",
        "input_tokens": 512,
        "output_tokens": 64,
        "deadline_s": 10.0,
        "max_dispatch_p95_ms": 10.0,
        "slo": {
            "ttft_p95_ms": 120.0,
            "e2e_p95_ms": 1500.0,
            "error_fraction": 0.01,
            "sweep_delivery_fraction": 0.95,
        },
    }
    (arm / "launch.json").write_text(json.dumps({
        "provenance": "MEASURED",
        "preset": preset,
        "model": "Qwen/Qwen3-1.7B",
        "commit": "abc123",
        "created_at": "2026-12-30T00:00:00Z",
        "policy": policy,
    }), encoding="utf-8")
    (trial / "schedule.json").write_text(json.dumps({
        "count": 2,
        "rate": rate,
        "start": 100.0,
        "sweep": False,
        "warm": False,
    }), encoding="utf-8")
    rows = []
    for i in range(2):
        due = 100.0 + i / rate
        tok_step = (e2e_ms - ttft_ms) / 1000.0 / 63.0
        groups = [[due + ttft_ms / 1000.0 + j * tok_step, [100 + j]] for j in range(64)]
        rows.append({
            "index": i,
            "due": due,
            "sent": due + 0.001,
            "end": due + e2e_ms / 1000.0,
            "status": 200,
            "error": None,
            "usage": {"prompt_tokens": 512, "completion_tokens": 64},
            "groups": groups,
        })
    (trial / "requests.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    (trial / "metrics.json").write_text(json.dumps({"verdict": "FEASIBLE"}), encoding="utf-8")
    if include_host:
        (arm / "host.jsonl").write_text(
            json.dumps({"t": 100.0, "used_mib": 6500.0, "watts": 95.0, "temp_c": 70.0, "sm_mhz": 2500, "reasons": 0}) + "\n",
            encoding="utf-8",
        )


def test_host_header_allowlist():
    assert is_allowed_host_header("127.0.0.1:8080", 8080) is True
    assert is_allowed_host_header("localhost:8080", 8080) is True
    assert is_allowed_host_header("[::1]:8080", 8080) is True
    assert is_allowed_host_header("127.0.0.1", 8080) is True
    assert is_allowed_host_header("evil.com", 8080) is False
    assert is_allowed_host_header("evil.com:8080", 8080) is False
    assert is_allowed_host_header("0.0.0.0:8080", 8080) is False
    assert is_allowed_host_header("127.0.0.1:9999", 8080) is False
    assert is_allowed_host_header(None, 8080) is False


def test_rejects_unexpected_host_and_writes(tmp_path: Path):
    status, _, body = handle_dashboard_request(
        "GET", "/api/overview", headers={"Host": "attacker.example"}, runs_dir=tmp_path, expected_port=8080
    )
    assert status == 421
    assert b"Host header" in body

    for method in ("POST", "PUT", "PATCH", "DELETE", "OPTIONS"):
        st, hdrs, _ = handle_dashboard_request(
            method, "/api/runs", headers={"Host": "127.0.0.1:8080"}, runs_dir=tmp_path, expected_port=8080
        )
        assert st == 405
        assert hdrs["Allow"] == "GET, HEAD"


def test_missing_state_never_fills_fake_values(tmp_path: Path):
    st, hdrs, body = handle_dashboard_request(
        "GET", "/api/overview", headers={"Host": "127.0.0.1:8080"}, runs_dir=tmp_path / "nope", expected_port=8080
    )
    assert st == 200
    assert "default-src 'self'" in hdrs["Content-Security-Policy"]
    data = json.loads(body)
    assert data["provenance"] == "MISSING"
    assert data["run_count"] == 0
    assert data["latest_run"] is None
    assert data["telemetry_status"] == "MISSING"


def test_demo_fixture_endpoints_and_offline_assets(tmp_path: Path):
    for path in ("/", "/static/styles.css", "/static/app.js"):
        st, hdrs, body = handle_dashboard_request(
            "GET", path, headers={"Host": "127.0.0.1:8080"}, runs_dir=tmp_path, demo=True, expected_port=8080
        )
        assert st == 200
        text = body.decode("utf-8")
        assert "http://" not in text and "https://" not in text
        assert "cdn" not in text.lower()
        assert "nvidia-logo" not in text.lower()
        assert "default-src 'self'" in hdrs["Content-Security-Policy"]

    st, _, css = handle_dashboard_request(
        "GET", "/static/styles.css", headers={"Host": "127.0.0.1:8080"}, runs_dir=tmp_path, demo=True, expected_port=8080
    )
    assert b"#0B0D0C" in css and b"#76B900" in css

    for ep in ("/api/overview", "/api/runs", "/api/compare", "/api/curve", "/api/telemetry"):
        st, _, body = handle_dashboard_request(
            "GET", ep, headers={"Host": "127.0.0.1:8080"}, runs_dir=tmp_path, demo=True, expected_port=8080
        )
        assert st == 200
        payload = json.loads(body)
        assert payload["provenance"] == "DEMO"


def test_measured_runs_and_missing_telemetry(tmp_path: Path):
    _write_fake_measured_run(tmp_path, "base_arm", "baseline", 4.0, 80.0, 900.0, include_host=False)
    _write_fake_measured_run(tmp_path, "tuned_arm", "tuned", 10.0, 105.0, 1300.0, include_host=True)

    st, _, body = handle_dashboard_request(
        "GET", "/api/compare", headers={"Host": "127.0.0.1:8080"}, runs_dir=tmp_path, expected_port=8080
    )
    assert st == 200
    cmp_data = json.loads(body)
    assert cmp_data["provenance"] == "MEASURED"
    assert cmp_data["status"] == "OK"
    assert cmp_data["baseline"]["metrics"]["peak_mib"]["mean"] is None
    assert cmp_data["tuned"]["metrics"]["peak_mib"]["mean"] == 6500.0
    assert any("TTFT p95 increased" in t for t in cmp_data["tradeoffs"])

    st, _, _ = handle_dashboard_request(
        "GET", "/api/runs/../../etc/passwd", headers={"Host": "127.0.0.1:8080"}, runs_dir=tmp_path, expected_port=8080
    )
    assert st in (400, 404)

    st, _, _ = handle_dashboard_request(
        "GET", "/static/../fixtures/demo_runs.json", headers={"Host": "127.0.0.1:8080"}, runs_dir=tmp_path, expected_port=8080
    )
    assert st == 404


def test_create_dashboard_server_refuses_non_loopback(tmp_path: Path):
    with pytest.raises(ValueError):
        create_dashboard_server(host="0.0.0.0", port=0, runs_dir=tmp_path)


def test_live_http_roundtrip(tmp_path: Path):
    server = create_dashboard_server(host="127.0.0.1", port=0, runs_dir=tmp_path, demo=True)
    port = server.server_address[1]
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(f"http://127.0.0.1:{port}/api/overview", timeout=3) as resp:
            assert resp.status == 200
            data = json.loads(resp.read().decode("utf-8"))
            assert data["provenance"] == "DEMO"

        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/overview", headers={"Host": "evil.local"})
        with pytest.raises(urllib.error.HTTPError) as exc_info:
            opener.open(req, timeout=3)
        assert exc_info.value.code == 421
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
