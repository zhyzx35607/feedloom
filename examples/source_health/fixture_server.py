"""用于订阅源状态示例的确定性本地 HTTP 服务。

服务不依赖外部网络，直接返回本目录中的响应文件。恢复源保持相同地址，
调用方可以先验证失败，再切换为成功响应并重试。

在仓库根目录直接运行::

    python3 examples/source_health/fixture_server.py --port 8768

进程启动时会将基础地址和路由表输出为 JSON。运行中的服务可以用下面的命令
切换恢复源::

    curl 'http://127.0.0.1:8768/__control/recovery?available=1'
"""

from __future__ import annotations

from collections import Counter
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import argparse
import json
from pathlib import Path
import threading
import time
from typing import Iterator
from urllib.parse import parse_qs, urlsplit


FIXTURE_DIR = Path(__file__).resolve().parent
HEALTHY_FILE = FIXTURE_DIR / "healthy.xml"
RECOVERED_FILE = FIXTURE_DIR / "recovered.xml"
INVALID_FILE = FIXTURE_DIR / "invalid.xml"
UNAVAILABLE_FILE = FIXTURE_DIR / "unavailable.txt"
TIMEOUT_FILE = FIXTURE_DIR / "timeout.txt"

HEALTHY_PATH = "/healthy.xml"
SUCCESS_PATH = "/success.xml"
INVALID_PATH = "/invalid.xml"
UNAVAILABLE_PATH = "/unavailable.xml"
HTTP_503_PATH = UNAVAILABLE_PATH
TIMEOUT_PATH = "/timeout.xml"
RECOVERING_PATH = "/recovering.xml"
RECOVERY_PATH = RECOVERING_PATH
RECOVERED_PATH = "/recovered.xml"

FIXTURE_PATHS = {
    "healthy": HEALTHY_PATH,
    "success": SUCCESS_PATH,
    "invalid": INVALID_PATH,
    "unavailable": UNAVAILABLE_PATH,
    "http_503": HTTP_503_PATH,
    "timeout": TIMEOUT_PATH,
    "recovering": RECOVERING_PATH,
    "recovery": RECOVERY_PATH,
    "recovered": RECOVERED_PATH,
}


class FixtureState:
    """Mutable state shared by handlers in one local fixture server."""

    def __init__(
        self,
        *,
        recovery_available: bool = False,
        timeout_delay: float = 0.0,
    ) -> None:
        self.recovery_available = recovery_available
        self.timeout_delay = max(0.0, timeout_delay)
        self.requests: Counter[str] = Counter()
        self._lock = threading.Lock()

    def record_request(self, path: str) -> None:
        with self._lock:
            self.requests[path] += 1

    def set_recovery_available(self, available: bool) -> None:
        with self._lock:
            self.recovery_available = bool(available)

    # This shorter alias keeps the state object convenient in small smoke tests.
    set_recovery = set_recovery_available

    def reset(self) -> None:
        with self._lock:
            self.recovery_available = False
            self.requests.clear()

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "recovery_available": self.recovery_available,
                "timeout_delay": self.timeout_delay,
                "requests": dict(self.requests),
            }


class FixtureRequestHandler(BaseHTTPRequestHandler):
    """Serve the local success and failure responses."""

    server: "FixtureHTTPServer"

    def do_GET(self) -> None:  # noqa: N802 - stdlib HTTP handler interface
        self._dispatch(send_body=True)

    def do_HEAD(self) -> None:  # noqa: N802 - stdlib HTTP handler interface
        self._dispatch(send_body=False)

    def do_POST(self) -> None:  # noqa: N802 - stdlib HTTP handler interface
        self._dispatch(send_body=True)

    def _dispatch(self, *, send_body: bool) -> None:
        parsed = urlsplit(self.path)
        path = parsed.path or "/"
        state = self.server.fixture_state
        state.record_request(path)

        if path == "/__state":
            self._send_json(state.snapshot(), send_body=send_body)
            return
        if path == "/__control/recovery":
            self._control_recovery(parse_qs(parsed.query), send_body=send_body)
            return
        if path in {HEALTHY_PATH, SUCCESS_PATH}:
            self._send_file(200, HEALTHY_FILE, "application/rss+xml; charset=utf-8", send_body)
            return
        if path == INVALID_PATH:
            self._send_file(200, INVALID_FILE, "application/rss+xml; charset=utf-8", send_body)
            return
        if path in {UNAVAILABLE_PATH, "/unavailable", "/http-503.xml"}:
            self._send_file(503, UNAVAILABLE_FILE, "text/plain; charset=utf-8", send_body)
            return
        if path in {TIMEOUT_PATH, "/timeout"}:
            self._send_timeout(parse_qs(parsed.query), send_body=send_body)
            return
        if path in {RECOVERING_PATH, "/recovering", "/recovery.xml", "/recovery"}:
            if state.recovery_available:
                self._send_file(200, RECOVERED_FILE, "application/rss+xml; charset=utf-8", send_body)
            else:
                self._send_file(503, UNAVAILABLE_FILE, "text/plain; charset=utf-8", send_body)
            return
        if path == RECOVERED_PATH:
            self._send_file(200, RECOVERED_FILE, "application/rss+xml; charset=utf-8", send_body)
            return
        self.send_error(404, "本地健康样例中不存在此路径")

    def _control_recovery(self, query: dict[str, list[str]], *, send_body: bool) -> None:
        values = query.get("available") or query.get("enabled") or query.get("state")
        if values:
            value = values[-1].strip().casefold()
            if value in {"1", "true", "yes", "on", "available", "ready", "success"}:
                self.server.fixture_state.set_recovery_available(True)
            elif value in {"0", "false", "no", "off", "unavailable", "failed", "failure"}:
                self.server.fixture_state.set_recovery_available(False)
            else:
                self._send_text(400, "available 参数应为 0 或 1。", send_body=send_body)
                return
        self._send_json(self.server.fixture_state.snapshot(), send_body=send_body)

    def _send_timeout(self, query: dict[str, list[str]], *, send_body: bool) -> None:
        delay = self.server.fixture_state.timeout_delay
        if query.get("delay"):
            try:
                delay = max(0.0, float(query["delay"][-1]))
            except ValueError:
                self._send_text(400, "delay 参数应为秒数。", send_body=send_body)
                return
        if delay:
            time.sleep(delay)
        self._send_file(504, TIMEOUT_FILE, "text/plain; charset=utf-8", send_body)

    def _send_file(
        self,
        status: int,
        path: Path,
        content_type: str,
        send_body: bool,
    ) -> None:
        body = path.read_bytes()
        self._send_bytes(status, body, content_type, send_body=send_body)

    def _send_text(self, status: int, text: str, *, send_body: bool) -> None:
        self._send_bytes(
            status,
            text.encode("utf-8"),
            "text/plain; charset=utf-8",
            send_body=send_body,
        )

    def _send_json(self, value: dict, *, send_body: bool) -> None:
        body = (json.dumps(value, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")
        self._send_bytes(200, body, "application/json; charset=utf-8", send_body=send_body)

    def _send_bytes(
        self,
        status: int,
        body: bytes,
        content_type: str,
        *,
        send_body: bool,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if send_body:
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def log_message(self, *_args: object) -> None:
        pass


class FixtureHTTPServer(ThreadingHTTPServer):
    """Thread-capable HTTP server serving the source-health fixtures."""

    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        server_address: tuple[str, int],
        fixture_state: FixtureState | None = None,
    ) -> None:
        self.fixture_state = fixture_state or FixtureState()
        # ``start_server`` waits for this event before returning.  Without it,
        # an immediate request could race the worker thread's first call to
        # ``serve_forever``.  The stopped event also lets ``stop_server`` avoid
        # calling ``shutdown`` after the serving loop has already exited.
        self._serve_started = threading.Event()
        self._serve_stopped = threading.Event()
        super().__init__(server_address, FixtureRequestHandler)

    def serve_forever(self, poll_interval: float = 0.5) -> None:
        """Run the HTTP loop and expose deterministic lifecycle state."""
        self._serve_started.set()
        try:
            super().serve_forever(poll_interval=poll_interval)
        finally:
            self._serve_stopped.set()

    @property
    def base_url(self) -> str:
        host, port = self.server_address[:2]
        display_host = "127.0.0.1" if host in {"0.0.0.0", "::", ""} else host
        if ":" in display_host and not display_host.startswith("["):
            display_host = f"[{display_host}]"
        return f"http://{display_host}:{port}"

    @property
    def urls(self) -> dict[str, str]:
        return fixture_urls(self.base_url)

    def set_recovery_available(self, available: bool) -> None:
        self.fixture_state.set_recovery_available(available)


# The alias makes the class easy to discover for callers that prefer the shorter name.
FixtureServer = FixtureHTTPServer


def fixture_urls(base_url: str) -> dict[str, str]:
    """Return all named endpoint URLs for a fixture server base URL."""
    root = base_url.rstrip("/")
    return {name: f"{root}{path}" for name, path in FIXTURE_PATHS.items()}


def start_server(
    host: str = "127.0.0.1",
    port: int = 0,
    *,
    recovery_available: bool = False,
    timeout_delay: float = 0.0,
    fixture_state: FixtureState | None = None,
) -> FixtureHTTPServer:
    """Start a fixture server in a daemon thread and return the server object."""
    state = fixture_state or FixtureState(
        recovery_available=recovery_available,
        timeout_delay=timeout_delay,
    )
    server = FixtureHTTPServer((host, port), state)
    thread = threading.Thread(
        target=server.serve_forever,
        kwargs={"poll_interval": 0.05},
        name="source-health-fixtures",
        daemon=True,
    )
    thread.start()
    server.thread = thread  # type: ignore[attr-defined]
    if not server._serve_started.wait(timeout=5):
        # This should only happen if the newly created thread cannot start.
        # Close the socket before surfacing the failure so callers do not leak
        # a listening port while handling the exception.
        server.server_close()
        raise RuntimeError("本地健康样例服务未能启动")
    return server


def stop_server(server: FixtureHTTPServer) -> None:
    """Stop a server returned by :func:`start_server`."""
    thread = getattr(server, "thread", None)
    if thread is not None and thread.is_alive():
        # ``shutdown`` must run from a thread other than ``serve_forever`` and
        # only after that loop has started.  The lifecycle events make this
        # safe for immediate cleanup and repeated calls.
        if server._serve_started.is_set() and not server._serve_stopped.is_set():
            server.shutdown()
        thread.join(timeout=5)
    server.server_close()


@contextmanager
def running_server(
    host: str = "127.0.0.1",
    port: int = 0,
    *,
    recovery_available: bool = False,
    timeout_delay: float = 0.0,
) -> Iterator[FixtureHTTPServer]:
    """Yield a started fixture server and stop it when the context exits."""
    server = start_server(
        host,
        port,
        recovery_available=recovery_available,
        timeout_delay=timeout_delay,
    )
    try:
        yield server
    finally:
        stop_server(server)


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="启动 Feedloom source-health 本地 HTTP 样例服务")
    parser.add_argument("--bind", default="127.0.0.1", help="监听地址，默认仅绑定本机")
    parser.add_argument("--port", type=int, default=8768, help="监听端口，默认 8768，使用 0 可随机分配")
    parser.add_argument(
        "--recovery-available",
        action="store_true",
        help="启动时让 recovering.xml 直接返回 200，默认先返回 503",
    )
    parser.add_argument(
        "--timeout-delay",
        type=float,
        default=0.0,
        help="timeout.xml 返回 HTTP 504 前等待的秒数，默认不等待",
    )
    return parser.parse_args()


def main() -> int:
    args = _arguments()
    server = FixtureHTTPServer(
        (args.bind, args.port),
        FixtureState(
            recovery_available=args.recovery_available,
            timeout_delay=args.timeout_delay,
        ),
    )
    print(
        json.dumps(
            {
                "base_url": server.base_url,
                "routes": server.urls,
                "control": f"{server.base_url}/__control/recovery?available=1",
            },
            ensure_ascii=False,
        ),
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
