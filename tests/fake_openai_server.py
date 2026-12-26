"""本地假 OpenAI-compatible 服务：只监听 127.0.0.1，自动化测试不依赖网络或付费 API。"""

from __future__ import annotations

import json
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


@dataclass
class FakeResponse:
    status: int = 200
    body: dict[str, Any] | None = None
    raw: bytes | None = None
    headers: dict[str, str] = field(default_factory=dict)
    delay: float = 0.0


def chat_completion(
    content: str,
    *,
    prompt_tokens: int = 120,
    completion_tokens: int = 30,
) -> dict[str, Any]:
    return {
        "id": "chatcmpl-fake",
        "object": "chat.completion",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }
        ],
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
        },
    }


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:  # noqa: A003
        return

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length)
        try:
            payload = json.loads(raw.decode("utf-8")) if raw else None
        except (UnicodeDecodeError, json.JSONDecodeError):
            payload = None
        api = self.server._api  # type: ignore[attr-defined]
        api.record(
            {
                "method": "POST",
                "path": self.path,
                "headers": {key.lower(): value for key, value in self.headers.items()},
                "json": payload,
            }
        )
        response = api.next_response(payload)
        self._send(api, response)

    def do_GET(self) -> None:  # noqa: N802
        api = self.server._api  # type: ignore[attr-defined]
        request = {
            "method": "GET",
            "path": self.path,
            "headers": {key.lower(): value for key, value in self.headers.items()},
            "json": None,
        }
        api.record(request)
        response = api.next_response(request)
        self._send(api, response)

    def _send(self, api: Any, response: FakeResponse) -> None:
        if response.delay > 0:
            time.sleep(response.delay)
        body = (
            response.raw
            if response.raw is not None
            else json.dumps(
                response.body if response.body is not None else {"error": {"message": "fake"}},
                ensure_ascii=False,
            ).encode("utf-8")
        )
        try:
            self.send_response(response.status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            for key, value in response.headers.items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(body)
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            return


class FakeOpenAIServer:
    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self._responses: deque[FakeResponse] = deque()
        self._lock = threading.Lock()
        self.responder: Callable[[Any], FakeResponse] | None = None
        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self._httpd.daemon_threads = True
        self._httpd._api = self  # type: ignore[attr-defined]
        self._thread = threading.Thread(
            target=self._httpd.serve_forever,
            kwargs={"poll_interval": 0.01},
            daemon=True,
        )

    @property
    def base_url(self) -> str:
        host, port = self._httpd.server_address[:2]
        return f"http://{host}:{port}/v1"

    def enqueue(self, response: FakeResponse | None = None, **kwargs: Any) -> None:
        with self._lock:
            self._responses.append(response or FakeResponse(**kwargs))

    def enqueue_content(self, content: str, **usage: int) -> None:
        self.enqueue(body=chat_completion(content, **usage))

    def next_response(self, request: Any = None) -> FakeResponse:
        if self.responder is not None:
            return self.responder(request)
        with self._lock:
            if self._responses:
                return self._responses.popleft()
        return FakeResponse(status=500, body={"error": {"message": "no fake response queued"}})

    def record(self, request: dict[str, Any]) -> None:
        with self._lock:
            self.requests.append(request)

    def __enter__(self) -> "FakeOpenAIServer":
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()
        self._thread.join(timeout=2.0)
