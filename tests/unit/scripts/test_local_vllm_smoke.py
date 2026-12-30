"""DEMO DATA fixtures for the streamed smoke-test assertions."""

import io
import json
from pathlib import Path
from runpy import run_path
from unittest.mock import patch

import pytest

smoke = run_path(str(Path(__file__).resolve().parents[3] / "scripts/local_vllm_smoke.py"))["smoke"]


@pytest.mark.parametrize("reasoning", ["", "hidden reasoning"])
def test_stream_requires_correct_answer_without_reasoning(tmp_path, reasoning):
    event = {
        "choices": [{
            "delta": {"content": "4", "reasoning_content": reasoning},
            "finish_reason": "stop",
        }],
    }
    usage = {"choices": [], "usage": {"prompt_tokens": 1, "completion_tokens": 1}}
    stream = io.BytesIO(f"data: {json.dumps(event)}\ndata: {json.dumps(usage)}\ndata: [DONE]\n".encode())
    with patch("urllib.request.build_opener") as build_opener:
        build_opener.return_value.open.return_value = stream
        if reasoning:
            with pytest.raises(RuntimeError, match="returned reasoning text"):
                smoke(tmp_path, "demo-model")
        else:
            smoke(tmp_path, "demo-model")
    request = json.loads((tmp_path / "request.json").read_text())
    assert request["chat_template_kwargs"] == {"enable_thinking": False}
    assert (tmp_path / "stream.jsonl").is_file()
