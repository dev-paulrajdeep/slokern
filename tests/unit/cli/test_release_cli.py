"""
Purpose: CLI tests for v0.1.0 release commands (doctor, serve, bench, report, dashboard, api).
Owner: Rajdeep
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from slokern import __version__
from slokern.cli.commands.bench import bench_command
from slokern.cli.commands.doctor import doctor_command
from slokern.cli.commands.report import report_command
from slokern.cli.commands.serve import serve_command
from slokern.cli.main import main


def _write_measured_run(root: Path, arm_name: str, preset: str, rate: float, ttft_ms: float, e2e_ms: float) -> None:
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


def test_version_flag(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    assert __version__ in capsys.readouterr().out


def test_doctor_json_output(capsys):
    with patch("slokern.cli.commands.doctor.probe_gpu", return_value={"available": False, "source": "missing", "error": "none"}):
        with patch("slokern.cli.commands.doctor.get_installed_version", return_value=None):
            with patch("slokern.cli.commands.doctor.is_port_free", return_value=True):
                rc = doctor_command(json_output=True)
    assert rc == 0
    data = json.loads(capsys.readouterr().out)
    assert data["version"] == __version__
    names = {c["name"] for c in data["checks"]}
    assert {"os", "python", "gpu", "vram", "vllm", "model_cache", "port", "power_mode"} == names
    statuses = {c["name"]: c["status"] for c in data["checks"]}
    assert statuses["gpu"] == "MISSING"
    assert statuses["vllm"] == "WARN"


def test_doctor_fails_on_wrong_vllm_version(capsys):
    with patch("slokern.cli.commands.doctor.probe_gpu", return_value={"available": False, "source": "missing", "error": "none"}):
        with patch("slokern.cli.commands.doctor.get_installed_version", return_value="0.9.9"):
            with patch("slokern.cli.commands.doctor.is_port_free", return_value=True):
                rc = doctor_command(json_output=True)
    assert rc == 2
    data = json.loads(capsys.readouterr().out)
    assert data["ok"] is False


def test_serve_print_command_warns_on_other_gpu(capsys):
    with patch("slokern.cli.commands.serve.probe_gpu", return_value={"available": True, "name": "RTX 4090"}):
        with patch("slokern.cli.commands.serve.get_installed_version", return_value="0.35.0"):
            rc = serve_command(preset="tuned", print_command=True, json_output=True)
    assert rc == 0
    data = json.loads(capsys.readouterr().out)
    assert "--attention-backend" in data["command"]
    assert "TRITON_ATTN" in data["command"]
    assert any("RTX 4090" in w for w in data["warnings"])


def test_serve_rejects_remote_bind_without_flag(capsys):
    rc = serve_command(host="0.0.0.0", json_output=True)
    assert rc == 1
    assert json.loads(capsys.readouterr().out)["ok"] is False


def test_serve_requires_pinned_vllm(capsys):
    with patch("slokern.cli.commands.serve.get_installed_version", return_value="0.34.0"):
        rc = serve_command(preset="baseline", json_output=True)
    assert rc == 4
    assert "0.35.0" in json.loads(capsys.readouterr().out)["error"]


def test_bench_unreachable_endpoint_exits_4(capsys):
    with patch.dict(sys.modules, {"aiohttp": object()}):
        with patch("slokern.cli.commands.bench._check_endpoint_reachable", return_value=False):
            rc = bench_command(url="http://127.0.0.1:59999", rate=2.0, duration=1.0, json_output=True)
    assert rc == 4
    assert json.loads(capsys.readouterr().out)["ok"] is False


def test_bench_invalid_args_exits_1(capsys):
    rc = bench_command(rate=-1.0, duration=5.0, json_output=True)
    assert rc == 1


def test_bench_exit_codes_for_verdicts(tmp_path: Path, capsys):
    for verdict, expected_rc in (("FEASIBLE", 0), ("INFEASIBLE", 2), ("INCONCLUSIVE", 3)):
        fake_res = {
            "offered_rps": 4.0,
            "achieved_rps": 4.0,
            "ttft_p95_ms": 90.0,
            "e2e_p95_ms": 900.0,
            "errors": 0,
            "count": 4,
            "verdict": verdict,
            "reasons": [] if verdict == "FEASIBLE" else ["TTFT"],
        }
        async def _fake_window(**kwargs):
            return fake_res
        with patch.dict(sys.modules, {"aiohttp": object()}):
            with patch("slokern.cli.commands.bench._check_endpoint_reachable", return_value=True):
                with patch("slokern.cli.commands.bench._run_window", side_effect=_fake_window):
                    with patch("slokern.cli.commands.bench.probe_gpu", return_value={"available": False}):
                        rc = bench_command(
                            url="http://127.0.0.1:8000",
                            rate=4.0,
                            duration=1.0,
                            output_dir=str(tmp_path / verdict),
                            json_output=True,
                        )
        assert rc == expected_rc
        payload = json.loads(capsys.readouterr().out)
        assert payload["telemetry_status"] == "MISSING"


def test_report_capacity_and_compare_json(tmp_path: Path, capsys):
    dir_a = tmp_path / "base"
    dir_b = tmp_path / "tuned"
    _write_measured_run(dir_a, "base_arm", "baseline", 4.0, 82.0, 920.0)
    _write_measured_run(dir_b, "tuned_arm", "tuned", 10.0, 108.0, 1380.0)
    rc = report_command(str(dir_a), compare_dir=str(dir_b), json_output=True)
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["format"] == "capacity"
    assert payload["provenance"] == "MEASURED"
    assert payload["comparison"]["status"] == "OK"
    assert payload["comparison"]["mode"] == "two_dir"


def test_main_routes_new_commands():
    with patch("slokern.cli.main.doctor_command", return_value=0) as m:
        assert main(["doctor", "--json"]) == 0
        m.assert_called_once()
    with patch("slokern.cli.main.serve_command", return_value=0) as m:
        assert main(["serve", "--preset", "tuned", "--print-command"]) == 0
        m.assert_called_once()
    with patch("slokern.cli.main.bench_command", return_value=0) as m:
        assert main(["bench", "--rate", "4.0", "--duration", "5"]) == 0
        m.assert_called_once()
    with patch("slokern.cli.main.dashboard_command", return_value=0) as m:
        assert main(["dashboard", "--demo", "--no-open"]) == 0
        m.assert_called_once()
    with patch("slokern.api.app.run_server") as m:
        assert main(["api", "--port", "8001"]) == 0
        m.assert_called_once_with(host="127.0.0.1", port=8001, artifacts_root="artifacts")
