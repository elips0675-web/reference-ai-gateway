"""Локальный OpenAI-совместимый фейк для проверки адаптера по настоящему HTTP.

Это не LLM: ответ — эхо уже маскированного промта. Нужен, чтобы прогнать
сетевой транспорт и SSE, когда ключа внешнего провайдера нет.

    uv run python -m scripts.fake_openai --port 8099 --log fake-openai.log

Затем шлюз запускается с `PROVIDER=openai` и
`OPENAI_BASE_URL=http://127.0.0.1:8099/v1`.
"""

import argparse
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


def estimate_tokens(text: str) -> int:
    return max(1, (len(text) + 3) // 4)


class FakeOpenAIHandler(BaseHTTPRequestHandler):
    log_path: Path | None = None
    protocol_version = "HTTP/1.1"

    def do_POST(self) -> None:  # noqa: N802 — имя задаёт stdlib
        if self.path.rstrip("/") != "/v1/chat/completions":
            self.send_error(404)
            return

        length = int(self.headers.get("content-length") or 0)
        body = json.loads(self.rfile.read(length) or b"{}")
        messages = body.get("messages") or [{}]
        prompt = messages[-1].get("content") or ""

        if self.log_path is not None:
            with self.log_path.open("a", encoding="utf-8") as handle:
                handle.write(prompt + "\n")

        text = f"[fake-openai] {prompt}"
        usage = {
            "prompt_tokens": estimate_tokens(prompt),
            "completion_tokens": estimate_tokens(text),
        }

        if body.get("stream"):
            self._stream(text, usage)
        else:
            self._json(text, usage)

    def _json(self, text: str, usage: dict) -> None:
        payload = json.dumps(
            {
                "id": "fake-completion",
                "object": "chat.completion",
                "choices": [
                    {"index": 0, "message": {"role": "assistant", "content": text}}
                ],
                "usage": usage,
            },
            ensure_ascii=False,
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _stream(self, text: str, usage: dict) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()

        for start in range(0, len(text), 10):
            event = {"choices": [{"delta": {"content": text[start : start + 10]}}]}
            self.wfile.write(f"data: {json.dumps(event, ensure_ascii=False)}\n\n".encode())
            self.wfile.flush()

        self.wfile.write(
            f"data: {json.dumps({'choices': [], 'usage': usage})}\n\n".encode()
        )
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()
        self.close_connection = True

    def log_message(self, format: str, *args) -> None:  # noqa: A002 — stdlib
        return


class FakeOpenAIServer(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address) -> None:
        # Нагрузочный клиент рвёт соединения — это не ошибка фейка.
        if isinstance(sys.exc_info()[1], ConnectionResetError):
            return
        super().handle_error(request, client_address)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8099)
    parser.add_argument("--log", default="")
    args = parser.parse_args()

    if args.log:
        FakeOpenAIHandler.log_path = Path(args.log).resolve()
        FakeOpenAIHandler.log_path.write_text("", encoding="utf-8")

    server = FakeOpenAIServer((args.host, args.port), FakeOpenAIHandler)
    print(f"fake openai: http://{args.host}:{args.port}/v1/chat/completions", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
