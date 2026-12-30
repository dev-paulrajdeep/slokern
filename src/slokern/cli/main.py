"""
Purpose: CLI entry point and command registration.
Owner: Rajdeep
Authority: Aligned with AGENTS.md Section 11, DEC-0014
"""

import argparse
import sys
from typing import List, Optional

from slokern import __version__
from slokern.cli.commands.bench import bench_command
from slokern.cli.commands.credentials import (
    credentials_setup_command,
    credentials_status_command,
    credentials_validate_command,
)
from slokern.cli.commands.dashboard import dashboard_command
from slokern.cli.commands.doctor import doctor_command
from slokern.cli.commands.optimize import optimize_command
from slokern.cli.commands.report import report_command
from slokern.cli.commands.serve import serve_command
from slokern.cli.commands.smoke_test import smoke_test_command
from slokern.cli.commands.validate import validate_command
from slokern.cli.commands.verify import verify_command
from slokern.config.secrets import load_runtime_secrets
from slokern.presets import DEFAULT_PRESET_NAME


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="slokern",
        description="SLOKern: Optimize inference. Verify performance.",
    )
    parser.add_argument("--version", action="version", version=f"slokern {__version__}")
    subparsers = parser.add_subparsers(dest="command", help="Available commands")

    # doctor
    doctor_p = subparsers.add_parser(
        "doctor",
        help="Check GPU, driver, VRAM, Python, vLLM, model cache, port, and power mode.",
    )
    doctor_p.add_argument("--host", default="127.0.0.1", help="Host interface for port check (default: 127.0.0.1).")
    doctor_p.add_argument("--port", type=int, default=8000, help="Port to check availability (default: 8000).")
    doctor_p.add_argument("--preset", default=DEFAULT_PRESET_NAME, help=f"Preset to check against (default: {DEFAULT_PRESET_NAME}).")
    doctor_p.add_argument("--model", help="Override target model ID for cache/preset check.")
    doctor_p.add_argument("--model-path", help="Explicit local model directory.")
    doctor_p.add_argument("--json", action="store_true", help="Output diagnostics as JSON.")

    # serve (vLLM launcher)
    serve_p = subparsers.add_parser(
        "serve",
        help="Start vLLM 0.35.0 with a chosen profile and clean Ctrl+C GPU release.",
    )
    serve_p.add_argument("--preset", default=DEFAULT_PRESET_NAME, help=f"Profile preset: baseline, {DEFAULT_PRESET_NAME} (aliases: base, tuned, best).")
    serve_p.add_argument("--model", help="Override Hugging Face model ID.")
    serve_p.add_argument("--model-path", help="Serve from an explicit local model directory.")
    serve_p.add_argument("--served-model-name", help="Override OpenAI served model name.")
    serve_p.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1).")
    serve_p.add_argument("--port", type=int, default=8000, help="Bind port (default: 8000).")
    serve_p.add_argument("--max-model-len", type=int, help="Override --max-model-len.")
    serve_p.add_argument("--gpu-memory-utilization", type=float, help="Override --gpu-memory-utilization.")
    serve_p.add_argument("--max-num-seqs", type=int, help="Override --max-num-seqs.")
    serve_p.add_argument("--max-num-batched-tokens", type=int, help="Override --max-num-batched-tokens.")
    serve_p.add_argument("--attention-backend", help="Override --attention-backend (e.g. TRITON_ATTN).")
    serve_p.add_argument("--long-prefill-token-threshold", type=int, help="Override --long-prefill-token-threshold.")
    eager_group = serve_p.add_mutually_exclusive_group()
    eager_group.add_argument("--enforce-eager", dest="enforce_eager", action="store_true", default=None, help="Force eager mode.")
    eager_group.add_argument("--no-enforce-eager", dest="enforce_eager", action="store_false", default=None, help="Enable CUDA graphs.")
    async_group = serve_p.add_mutually_exclusive_group()
    async_group.add_argument("--async-scheduling", dest="async_scheduling", action="store_true", default=None, help="Enable async scheduling.")
    async_group.add_argument("--no-async-scheduling", dest="async_scheduling", action="store_false", default=None, help="Disable async scheduling.")
    serve_p.add_argument("--allow-remote", action="store_true", help="Allow binding beyond loopback hosts.")
    serve_p.add_argument("--online", action="store_true", help="Allow Hugging Face online lookup instead of offline mode.")
    serve_p.add_argument("--print-command", action="store_true", help="Print resolved vLLM command and exit.")
    serve_p.add_argument("--dry-run", action="store_true", help="Validate preset and print command without launching.")
    serve_p.add_argument("--startup-timeout", type=float, default=180.0, help="Health-check timeout in seconds (default: 180).")
    serve_p.add_argument("--json", action="store_true", help="Output structured JSON status.")

    # bench
    bench_p = subparsers.add_parser(
        "bench",
        help="Run a bounded open-loop capacity test against an SLO.",
    )
    bench_p.add_argument("--url", default="http://127.0.0.1:8000", help="Target vLLM base URL (default: http://127.0.0.1:8000).")
    bench_p.add_argument("--model", default="slokern-qwen3-1.7b", help="Served model name (default: slokern-qwen3-1.7b).")
    bench_p.add_argument("--rate", type=float, default=4.0, help="Offered arrival rate in req/s (default: 4.0).")
    bench_p.add_argument("--duration", type=float, default=20.0, help="Measurement duration in seconds (default: 20.0).")
    bench_p.add_argument("--warmup", type=float, default=0.0, help="Warmup duration in seconds (default: 0.0).")
    bench_p.add_argument("--prompt-tokens", type=int, default=512, help="Target prompt token length (default: 512).")
    bench_p.add_argument("--output-tokens", type=int, default=64, help="Forced output token length (default: 64).")
    bench_p.add_argument("--prompts-file", help="Path to JSON file containing a list of prompt strings.")
    bench_p.add_argument("--seed", type=int, default=42, help="RNG seed for generated prompts (default: 42).")
    bench_p.add_argument("--ttft-p95-ms", type=float, default=120.0, help="SLO p95 TTFT ceiling in ms (default: 120).")
    bench_p.add_argument("--e2e-p95-ms", type=float, default=1500.0, help="SLO p95 E2E ceiling in ms (default: 1500).")
    bench_p.add_argument("--max-error-rate", type=float, default=0.01, help="SLO max error fraction (default: 0.01).")
    bench_p.add_argument("--min-delivery", type=float, default=0.95, help="Sweep achieved/offered delivery floor (default: 0.95).")
    bench_p.add_argument("--deadline-s", type=float, default=10.0, help="Per-request HTTP timeout in seconds (default: 10).")
    bench_p.add_argument("--sweep", action="store_true", help="Enforce sweep delivery fraction gate.")
    bench_p.add_argument("--strict-token-ids", action="store_true", help="Require exact prompt_tokens/output_tokens match.")
    bench_p.add_argument("--preset", default="custom", help="Label stored with run metadata (e.g. baseline or tuned).")
    bench_p.add_argument("--output-dir", help="Directory to persist run bundle (default: runs/bench-<utc>).")
    bench_p.add_argument("--json", action="store_true", help="Output result as JSON.")

    # report
    report_p = subparsers.add_parser(
        "report",
        help="Summarize and compare saved capacity runs or legacy search_result.json experiments.",
    )
    report_p.add_argument("experiment_dir", help="Directory containing saved run artifacts.")
    report_p.add_argument("--compare", dest="compare_dir", help="Optional second directory to compare against.")
    report_p.add_argument("--output-dir", help="Directory to write report artifacts (defaults to experiment_dir).")
    report_p.add_argument("--json", action="store_true", help="Output summary as JSON.")

    # dashboard
    dash_p = subparsers.add_parser(
        "dashboard",
        help="Start the minimal offline read-only local web dashboard on 127.0.0.1.",
    )
    dash_p.add_argument("--runs-dir", help="Directory containing saved benchmark runs (default: runs).")
    dash_p.add_argument("--port", type=int, default=8080, help="Port on 127.0.0.1 (default: 8080).")
    dash_p.add_argument("--demo", action="store_true", help="Load bundled synthetic DEMO fixture (labeled DEMO).")
    dash_p.add_argument("--no-open", action="store_true", help="Do not open a web browser automatically.")
    dash_p.add_argument("--json", action="store_true", help="Output startup info as JSON.")

    # api (relocated legacy control-plane HTTP API server)
    api_p = subparsers.add_parser(
        "api",
        help="Run the SLOKern legacy control-plane HTTP API server.",
    )
    api_p.add_argument("--host", default="127.0.0.1", help="Host interface to bind (default: 127.0.0.1)")
    api_p.add_argument("--port", type=int, default=8001, help="Port to listen on (default: 8001)")
    api_p.add_argument("--artifacts-dir", default="artifacts", help="Artifacts root directory")

    # smoke-test
    smoke_parser = subparsers.add_parser(
        "smoke-test",
        help="Run preflight probe checking endpoint health and request latency.",
    )
    smoke_parser.add_argument(
        "--adapter",
        choices=["vllm", "local", "nebius", "fake"],
        help="Serving backend adapter (vllm, local, nebius, fake). Defaults to vllm (or SLOKERN_ADAPTER).",
    )
    smoke_parser.add_argument("--model", help="Target model identifier.")
    smoke_parser.add_argument("--base-url", help="Base URL of the serving endpoint.")
    smoke_parser.add_argument(
        "--prompt",
        default="SLOKern preflight smoke test probe.",
        help="Prompt text for test probe request.",
    )
    smoke_parser.add_argument(
        "--artifact-path",
        help="Path to persist smoke test result JSON (default: artifacts/smoke_test_result.json).",
    )
    smoke_parser.add_argument(
        "--stream",
        action="store_true",
        help="Execute probe in streaming mode to verify TokenChunk streaming and measure TTFT.",
    )

    # optimize
    opt_parser = subparsers.add_parser(
        "optimize",
        help="Run a bounded optimization experiment under capability gating.",
    )
    opt_parser.add_argument("spec_file", help="Path to ExperimentSpec JSON file.")
    opt_parser.add_argument(
        "--adapter",
        choices=["vllm", "local", "nebius", "fake"],
        help="Serving backend adapter (vllm, local, nebius, fake). Defaults to vllm (or SLOKERN_ADAPTER).",
    )
    opt_parser.add_argument(
        "--objective",
        help="Ranking objective (e.g. min_p95_ttft, max_throughput_under_slo, min_cost_under_slo).",
    )
    opt_parser.add_argument(
        "--output-dir",
        help="Directory to persist experiment artifacts (default: artifacts).",
    )
    opt_parser.add_argument(
        "--verify",
        "--auto-verify",
        dest="verify",
        action="store_true",
        help="Execute independent verification rerun (Run 6) immediately after candidate search.",
    )

    # verify
    verify_p = subparsers.add_parser(
        "verify",
        help="Independently rerun and audit the winning candidate under a fresh run ID.",
    )
    verify_p.add_argument("spec_file", help="Path to ExperimentSpec JSON file.")
    verify_p.add_argument("search_result", help="Path to SearchResult JSON file.")
    verify_p.add_argument(
        "--adapter",
        choices=["vllm", "local", "nebius", "fake"],
        help="Serving backend adapter (vllm, local, nebius, fake). Defaults to vllm (or SLOKERN_ADAPTER).",
    )
    verify_p.add_argument(
        "--output-dir",
        help="Directory to persist verification artifacts (default: artifacts).",
    )

    # validate
    validate_p = subparsers.add_parser(
        "validate",
        help="Validate an ExperimentSpec JSON file and budget limits.",
    )
    validate_p.add_argument("spec_file", help="Path to ExperimentSpec JSON file.")

    # credentials
    cred_parser = subparsers.add_parser(
        "credentials",
        help="Inspect, set up, and validate runtime credentials.",
    )
    cred_subparsers = cred_parser.add_subparsers(dest="cred_action", help="Credential actions")

    status_p = cred_subparsers.add_parser("status", help="Check credential status without exposing values.")
    status_p.add_argument("--secrets-file", help="Explicit path to secrets file.")
    status_p.add_argument("--json", action="store_true", help="Output status as JSON.")

    setup_p = cred_subparsers.add_parser("setup", help="Display instructions for secure credential configuration.")
    setup_p.add_argument("--source", help="Filter setup guidance by source (env, file).")

    val_p = cred_subparsers.add_parser("validate", help="Validate credentials format and remote authentication.")
    val_p.add_argument("--offline", action="store_true", help="Perform offline syntax check without contacting endpoint.")
    val_p.add_argument("--secrets-file", help="Explicit path to secrets file.")
    val_p.add_argument("--timeout", type=float, default=15.0, help="Network timeout in seconds (default: 15).")

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    if sys.platform == "win32":
        try:
            if hasattr(sys.stdout, "reconfigure"):
                sys.stdout.reconfigure(encoding="utf-8", errors="replace")
            if hasattr(sys.stderr, "reconfigure"):
                sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    load_runtime_secrets()

    parser = build_parser()
    args = parser.parse_args(argv if argv is not None else sys.argv[1:])

    if not args.command:
        parser.print_help()
        return 1

    try:
        if args.command == "doctor":
            return doctor_command(
                host=args.host,
                port=args.port,
                preset=args.preset,
                model=args.model,
                model_path=args.model_path,
                json_output=args.json,
            )
        elif args.command == "serve":
            return serve_command(
                preset=args.preset,
                model=args.model,
                model_path=args.model_path,
                served_model_name=args.served_model_name,
                host=args.host,
                port=args.port,
                max_model_len=args.max_model_len,
                gpu_memory_utilization=args.gpu_memory_utilization,
                max_num_seqs=args.max_num_seqs,
                max_num_batched_tokens=args.max_num_batched_tokens,
                enforce_eager=args.enforce_eager,
                attention_backend=args.attention_backend,
                long_prefill_token_threshold=args.long_prefill_token_threshold,
                async_scheduling=args.async_scheduling,
                allow_remote=args.allow_remote,
                offline=not args.online,
                print_command=args.print_command,
                dry_run=args.dry_run,
                startup_timeout_s=args.startup_timeout,
                json_output=args.json,
            )
        elif args.command == "bench":
            return bench_command(
                url=args.url,
                model=args.model,
                rate=args.rate,
                duration=args.duration,
                warmup=args.warmup,
                prompt_tokens=args.prompt_tokens,
                output_tokens=args.output_tokens,
                prompts_file=args.prompts_file,
                seed=args.seed,
                ttft_p95_ms=args.ttft_p95_ms,
                e2e_p95_ms=args.e2e_p95_ms,
                max_error_rate=args.max_error_rate,
                min_delivery=args.min_delivery,
                deadline_s=args.deadline_s,
                sweep=args.sweep,
                strict_token_ids=args.strict_token_ids,
                output_dir=args.output_dir,
                preset=args.preset,
                json_output=args.json,
            )
        elif args.command == "dashboard":
            return dashboard_command(
                runs_dir=args.runs_dir,
                port=args.port,
                demo=args.demo,
                no_open=args.no_open,
                json_output=args.json,
            )
        elif args.command == "api":
            from slokern.api.app import run_server
            run_server(host=args.host, port=args.port, artifacts_root=args.artifacts_dir)
            return 0
        elif args.command == "smoke-test":
            smoke_kwargs = {
                "adapter": args.adapter,
                "model": args.model,
                "base_url": args.base_url,
                "prompt": args.prompt,
            }
            if getattr(args, "artifact_path", None):
                smoke_kwargs["artifact_path"] = args.artifact_path
            if getattr(args, "stream", False):
                smoke_kwargs["stream"] = args.stream
            return smoke_test_command(**smoke_kwargs)
        elif args.command == "optimize":
            kwargs = {}
            if getattr(args, "verify", False):
                kwargs["auto_verify"] = True
            return optimize_command(
                spec_file=args.spec_file,
                adapter=args.adapter,
                objective=args.objective,
                output_dir=args.output_dir,
                **kwargs,
            )
        elif args.command == "verify":
            return verify_command(
                spec_file=args.spec_file,
                search_result_file=args.search_result,
                adapter=args.adapter,
                output_dir=args.output_dir,
            )
        elif args.command == "report":
            report_kwargs = {
                "experiment_dir": args.experiment_dir,
                "output_dir": args.output_dir,
            }
            if getattr(args, "compare_dir", None):
                report_kwargs["compare_dir"] = args.compare_dir
            if getattr(args, "json", False):
                report_kwargs["json_output"] = args.json
            return report_command(**report_kwargs)
        elif args.command == "validate":
            return validate_command(spec_file=args.spec_file)
        elif args.command == "credentials":
            if args.cred_action == "status":
                return credentials_status_command(secrets_file=args.secrets_file, json_output=args.json)
            elif args.cred_action == "setup":
                return credentials_setup_command(source=args.source)
            elif args.cred_action == "validate":
                return credentials_validate_command(
                    offline=args.offline,
                    secrets_file=args.secrets_file,
                    timeout_s=args.timeout,
                )
            else:
                print("Usage: slokern credentials {status,setup,validate} ...", file=sys.stderr)
                return 1
        else:
            parser.print_help(file=sys.stderr)
            return 1
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
