"""本地文本引擎的响应边界。"""
import io
import json
import sys
from urllib.error import HTTPError

import pytest

import llm_http_run as runner


@pytest.mark.parametrize("data,error", [
    (b"", "bad_json"),
    (b"{", "bad_json"),
    (b"[]", "bad_response"),
    (b'{"message":true}', "bad_response"),
    (b'{"message":{"content":42}}', "bad_response"),
    (b'{"message":{"tool_calls":"bad"}}', "bad_response"),
    (b'{"message":{"tool_calls":[{"function":null}]}}', "bad_response"),
    (b'{"message":{"tool_calls":[{"function":{"name":"test","arguments":5}}]}}', "bad_response"),
    (b'{"message":{"content":"ok"},"eval_count":"5"}', "bad_response"),
    (b"x" * 513, "response_too_large"),
    (b'{"message":{"content":"ok"}}', None),
    (b'{"message":{"tool_calls":[{"function":{"name":"test"}}]}}', None),
    (None, "http_503"),
])
def test_local_response_bounded(tmp_path, monkeypatch, data, error):
    class Response(io.BytesIO):
        status = 200

        def read(self, size=-1):
            assert 0 < size <= (400 if data is None else 513)
            return super().read(size)

    def reply(*args, **kwargs):
        if data is None:
            raise HTTPError("http://local", 503, "stopped", {}, Response(b"x" * 4096))
        return Response(data)

    path = tmp_path / "input.json"
    out = tmp_path / "out.txt"
    path.write_text(json.dumps({"output": str(out), "endpoint": "http://local", "model": "test"}))
    monkeypatch.setattr(sys, "argv", ["llm_http_run", str(path)])
    monkeypatch.setattr(runner.safenet, "safe_urlopen", reply)
    monkeypatch.setattr(runner, "MAX_RESPONSE_BYTES", 512)
    assert runner.main() == int(error is not None)
    receipt = json.loads((tmp_path / "input-receipt.json").read_text())
    assert receipt.get("error", {}).get("code") == error
    assert out.exists() == (error is None)
    if data is None:
        assert len(receipt["detail"]) == 400
