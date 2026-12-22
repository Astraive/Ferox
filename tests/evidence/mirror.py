"""A local package mirror for tests. It can fail on purpose, once per scripted fault."""
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import json
import re
import threading


class Mirror:
    """Serves a directory. Use it in a "with" block.

    aliases maps a directory name to another one, like a "last" link. faults maps a path to what its next requests
    get, one entry each: a number is an HTTP status, ("cut", N) ends after N bytes, ("hold", N) sends N bytes and
    goes on once "release" is set, and ("headers", {...}) sends other headers (None: leaves one out).
    """

    def __init__(self, root: Path, aliases: dict | None = None, faults: dict | None = None):
        self.root, self.aliases, self.faults = root, aliases or {}, faults or {}
        self.requests: list[tuple[str, int, str | None]] = []  # path, status, requested range
        self.weak = ""  # "W/" makes the revisions weak
        self.held, self.release = threading.Event(), threading.Event()
        mirror = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                mirror.answer(self)

            def log_message(self, *arguments):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.handle_error = lambda *arguments: None  # a reader that was ended on purpose
        self.server.daemon_threads = True
        self.address = f"http://127.0.0.1:{self.server.server_port}"

    def __enter__(self):
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()
        return self

    def __exit__(self, *arguments):
        self.release.set()
        self.server.shutdown()
        self.server.server_close()

    def count(self, name: str) -> int:
        return sum(path.endswith(name) for path, _, _ in self.requests)

    def answer(self, request: BaseHTTPRequestHandler) -> None:
        path = request.path.lstrip("/")
        for alias, directory in self.aliases.items():
            if path.startswith(alias + "/"):
                path = directory + path.removeprefix(alias)
        fault = self.faults[path].pop(0) if self.faults.get(path) else None
        file = self.root / path
        headers = fault[1] if fault and not isinstance(fault, int) and fault[0] == "headers" else {}
        status = fault if isinstance(fault, int) else 302 if "Location" in headers else 200 if file.is_file() else 404
        data = file.read_bytes() if status == 200 else b""
        revision = f'{self.weak}"{sha256(data).hexdigest()[:16]}"'
        start, wanted = 0, request.headers.get("Range")
        if status == 200 and wanted and request.headers.get("If-Range") == revision:
            start = int(re.fullmatch(r"bytes=(\d+)-", wanted)[1])
            status = 206 if start < len(data) else 416
        self.requests.append((request.path, status, wanted))
        request.send_response(status)
        if status == 206:
            request.send_header("Content-Range", f"bytes {start}-{len(data) - 1}/{len(data)}")
        body = data[start:] if status in (200, 206) else b""
        for name, value in ({"ETag": revision, "Content-Length": str(len(body))} | headers).items():
            if value is not None:
                request.send_header(name, value)
        request.end_headers()
        if fault is None or isinstance(fault, int) or headers:
            request.wfile.write(body)
            return
        action, size = fault
        request.wfile.write(body[:size])
        request.wfile.flush()
        if action == "hold":
            self.held.set()
            self.release.wait(60)
            request.wfile.write(body[size:])


def named(value: object, **places: object) -> object:
    """Put a fixed name in place of each address or directory that differs from run to run."""
    text = json.dumps(value, ensure_ascii=False)
    for name, place in places.items():
        text = text.replace(str(getattr(place, "address", place)), name)
    return json.loads(text)
