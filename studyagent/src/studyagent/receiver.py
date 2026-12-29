"""A local OTLP/HTTP endpoint that turns coding agents' telemetry into the session's Study Events.

It listens on 127.0.0.1 only and, unless started without one, takes events only with the recording's token, so an
agent outside the study that happens to export telemetry cannot write into a participant's session. Metrics and
traces are accepted and dropped, so an agent set to send them does not report errors.
"""

from __future__ import annotations

import copy
import gzip
import hmac
import json
import sys
import threading
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from .agents import State, translate
from .folder import Writer
from .otlp import Record, now_ms, records

TOKEN_HEADER = "x-studyagent-token"
MAX_BODY = 16 * 1024 * 1024  # one export batch; agents send every few seconds
ACCEPTED = {"/v1/logs", "/v1/metrics", "/v1/traces"}
FUTURE_MS = 60_000  # an event dated later than this after its arrival comes from a wrong clock, not the session
TIMEOUT_S = 30  # a connection that sends nothing for this long is closed
MAX_CONNECTIONS = 32  # agents keep one or two open; more are refused, so a stuck client cannot use up memory


def _inflate(body: bytes, encoding: str) -> bytes:
    """A gzip or deflate body, refused when it would grow past MAX_BODY."""
    if encoding in ("", "identity"):
        return body
    if encoding not in ("gzip", "deflate"):
        raise ValueError(f"unsupported Content-Encoding {encoding!r}")
    wbits = 16 + zlib.MAX_WBITS if encoding == "gzip" else zlib.MAX_WBITS
    inflater = zlib.decompressobj(wbits)
    out = inflater.decompress(body, MAX_BODY + 1)
    if len(out) > MAX_BODY or inflater.unconsumed_tail:
        raise OverflowError("body too large")
    return out


def _chunked(stream) -> bytes:
    """A body sent with Transfer-Encoding: chunked (RFC 9112, 7.1), refused past MAX_BODY."""
    parts, total = [], 0
    while True:
        line = stream.readline(1024)
        try:
            size = int(line.split(b";", 1)[0].strip(), 16)
        except ValueError:
            raise ValueError("a chunk without a size") from None
        if size < 0 or total + size > MAX_BODY:
            raise OverflowError("body too large")
        if size == 0:
            while stream.readline(1024) not in (b"\r\n", b"\n", b""):  # trailers, if any
                pass
            return b"".join(parts)
        chunk = stream.read(size)
        if len(chunk) != size or stream.read(2) != b"\r\n":
            raise ValueError("a chunk cut short")
        parts.append(chunk)
        total += size


class Recording:
    """The receiver's state: the writer, the adapters' memory, the token, and what it has refused."""

    def __init__(self, writer: Writer, policy: str, token: str | None, log=None):
        self.writer, self.policy, self.token = writer, policy, token
        saved = writer.saved
        self.state = State(announced=set(saved.get("announced", [])), codex_main=set(saved.get("codexMain", [])))
        self.lock = threading.Lock()
        self.refused: dict[str, int] = {}
        self.until_ms: int | None = None  # set when the followed session stops
        self.log = log or (lambda message: print(message, file=sys.stderr, flush=True))
        self._told: set[str] = set()

    def refuse(self, reason: str) -> None:
        with self.lock:
            self.refused[reason] = self.refused.get(reason, 0) + 1
        if reason not in self._told:  # say each reason once, not once a batch
            self._told.add(reason)
            self.log(f"StudyAgent refused telemetry: {reason}")

    def take(self, body: dict) -> int:
        return self.take_records(records(body))

    def take_records(self, found: list[Record]) -> int:
        """Translate and save one batch, or nothing of it: when saving fails, the adapters forget the batch too,
        so the agent's retry announces its sessions again."""
        with self.lock:
            before = copy.deepcopy(self.state)
            try:
                events = [e for r in found for e in translate(r, self.policy, self.state)]
                adapters = {"announced": sorted(self.state.announced), "codexMain": sorted(self.state.codex_main)}
                until = now_ms() + FUTURE_MS
                until = until if self.until_ms is None else min(until, self.until_ms)
                return self.writer.write(events, until_ms=until, adapters=adapters)
            except BaseException:
                self.state = before
                raise


def handler():
    class Handler(BaseHTTPRequestHandler):
        server_version = "StudyAgent"
        protocol_version = "HTTP/1.1"
        timeout = TIMEOUT_S

        def _answer(self, status: int, body: dict, close: bool = False) -> None:
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            if close:  # the body was not read, so the connection cannot carry another request
                self.send_header("Connection", "close")
                self.close_connection = True
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):  # noqa: N802 - the http.server API
            if urlsplit(self.path).path != "/health":
                return self._answer(404, {"error": "not found"})
            w = self.server.recording.writer
            return self._answer(200, {"recorder": "studyagent-live", "events": w.seq, "byType": w.counts})

        def _body(self) -> bytes | None:
            """The request body, or None after answering why it was not read."""
            recording = self.server.recording
            if "chunked" in (self.headers.get("Transfer-Encoding") or "").lower():
                try:
                    return _chunked(self.rfile)
                except OverflowError:
                    recording.refuse("a request larger than 16 MiB")
                    self._answer(413, {"error": "too large"}, close=True)
                except (ValueError, OSError):
                    recording.refuse("a request whose chunks were cut short")
                    self._answer(400, {"error": "bad chunks"}, close=True)
                return None
            try:
                length = int(self.headers.get("Content-Length", ""))
            except ValueError:
                recording.refuse("a request without Content-Length")
                self._answer(411, {"error": "Content-Length required"}, close=True)
                return None
            if length < 0 or length > MAX_BODY:
                recording.refuse("a request larger than 16 MiB")
                self._answer(413, {"error": "too large"}, close=True)
                return None
            return self.rfile.read(length)

        def do_POST(self):  # noqa: N802 - the http.server API
            recording = self.server.recording
            path = urlsplit(self.path).path
            if path not in ACCEPTED:
                return self._answer(404, {"error": "not an OTLP path"}, close=True)
            # The token is checked before the body is read, so a program without it cannot make StudyAgent hold
            # megabytes.
            if recording.token is not None and not hmac.compare_digest(
                (self.headers.get(TOKEN_HEADER) or "").encode(), recording.token.encode()
            ):
                recording.refuse("a request without this recording's token (an agent set up for another session?)")
                return self._answer(401, {"error": "missing or wrong token"}, close=True)
            body = self._body()
            if body is None:
                return None
            if path != "/v1/logs":
                return self._answer(200, {})
            kind = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if kind != "application/json":
                recording.refuse(f"{kind or 'unlabelled'} telemetry: set the agent to send OTLP as JSON (http/json)")
                return self._answer(415, {"error": "send OTLP/HTTP JSON"})
            try:
                data = json.loads(_inflate(body, (self.headers.get("Content-Encoding") or "").strip().lower()))
            except OverflowError:
                recording.refuse("a request larger than 16 MiB once unpacked")
                return self._answer(413, {"error": "too large"})
            except (ValueError, RecursionError, zlib.error, gzip.BadGzipFile, UnicodeDecodeError):
                recording.refuse("a request that is not valid JSON")
                return self._answer(400, {"error": "not JSON"})
            try:
                recording.take(data)
            except OSError as error:  # the disk: the agent keeps working, and the problem is said once
                recording.refuse(f"events that could not be saved ({error.strerror or error})")
                return self._answer(503, {"error": "could not save"})
            except Exception as error:  # a record no adapter foresaw: refused, and the receiver keeps running
                recording.refuse(f"a batch StudyAgent could not read ({type(error).__name__})")
                return self._answer(400, {"error": "could not read"})
            return self._answer(200, {"partialSuccess": {}})

        def log_message(self, format, *args):  # noqa: A002 - the http.server API
            return  # requests are not logged: their headers name the agent's account

    return Handler


class Server(ThreadingHTTPServer):
    """An HTTP server that takes at most MAX_CONNECTIONS connections at a time and serves one Recording."""

    daemon_threads = True

    def __init__(self, address):
        super().__init__(address, handler())
        self.recording: Recording | None = None
        self._slots = threading.BoundedSemaphore(MAX_CONNECTIONS)

    def process_request(self, request, client_address):
        if not self._slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()


def bind(port: int, host: str = "127.0.0.1") -> Server:
    """Take the port, before anything is written, so a port in use stops StudyAgent with no folder touched."""
    if host not in ("127.0.0.1", "::1", "localhost"):
        raise ValueError("StudyAgent listens on this computer only")
    return Server((host, port))


def start(server: Server, recording: Recording) -> Server:
    """Serve the recording in a background thread; call shutdown() on the server to stop."""
    server.recording = recording
    threading.Thread(target=server.serve_forever, name="studyagent-receiver", daemon=True).start()
    return server


def serve(recording: Recording, port: int, host: str = "127.0.0.1") -> Server:
    """Bind and start in one step."""
    return start(bind(port, host), recording)
