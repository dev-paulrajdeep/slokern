"""Check one live Qwen3 chat stream and save the request and timestamped SSE."""

import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path


def smoke(run_dir: Path, model_name: str) -> None:
    payload = {
        "model": model_name,
        "messages": [{"role": "user", "content": "What is 2 + 2? Reply with only the digit."}],
        "temperature": 0,
        "max_tokens": 16,
        "stream": True,
        "stream_options": {"include_usage": True},
        "chat_template_kwargs": {"enable_thinking": False},
    }
    body = json.dumps(payload).encode()
    (run_dir / "request.json").write_bytes(body)
    request = urllib.request.Request(
        "http://127.0.0.1:18000/v1/chat/completions",
        data=body,
        headers={"Content-Type": "application/json"},
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    content = []
    finish_reason = usage = None
    done = False
    started_ns = time.monotonic_ns()
    try:
        response = opener.open(request, timeout=60)
    except urllib.error.HTTPError as error:
        body = error.read().decode(errors="replace")
        (run_dir / "http-error.txt").write_text(body)
        raise RuntimeError(f"HTTP {error.code}: {body}") from error
    with response, (run_dir / "stream.jsonl").open("w") as trace:
        for raw_line in response:
            line = raw_line.decode().rstrip("\r\n")
            if not line.startswith("data:"):
                continue
            trace.write(json.dumps({"elapsed_ns": time.monotonic_ns() - started_ns, "sse": line}) + "\n")
            data = line.removeprefix("data:").strip()
            if data == "[DONE]":
                done = True
                break
            event = json.loads(data)
            if event.get("error"):
                raise RuntimeError(event["error"])
            usage = event.get("usage") or usage
            for choice in event.get("choices", []):
                delta = choice.get("delta", {})
                if delta.get("reasoning") or delta.get("reasoning_content"):
                    raise RuntimeError("The stream returned reasoning text")
                content.append(delta.get("content") or "")
                finish_reason = choice.get("finish_reason") or finish_reason

    answer = "".join(content).strip()
    if (answer, finish_reason, done) != ("4", "stop", True) or not usage:
        raise RuntimeError(f"Unexpected stream outcome: {answer=}, {finish_reason=}, {done=}, {usage=}")
    print(json.dumps({"answer": answer, "finish_reason": finish_reason, "usage": usage}))


if __name__ == "__main__":
    smoke(Path(sys.argv[1]), sys.argv[2])
