import json
import os
import re
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

PAGE = Path(__file__).resolve().parents[1] / "ui" / "studio.html"
TAKE = "[a-f0-9]{32}"
KINDS = {".webm": "video/webm", ".mp4": "video/mp4"}
LIMIT = 64 << 20


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = os.name != "nt"
    address_family = socket.AF_INET


class Studio:
    def __init__(self, coach, key, port=47811):
        studio = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            timeout = 15

            def log_message(self, *args):
                pass

            def send(self, body, kind="application/json", status=200):
                if not isinstance(body, bytes):
                    body = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header(
                    "Content-Security-Policy",
                    "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; media-src 'self' blob:; img-src 'self' data:; worker-src blob:; frame-ancestors 'none'",
                )
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                self.wfile.write(body)

            def fail(self, status, text):
                self.close_connection = True
                self.send({"error": text}, status=status)

            def file(self, path):
                size = path.stat().st_size
                match = re.fullmatch(
                    r"bytes=(\d+)-(\d*)", self.headers.get("Range", "")
                )
                start = int(match[1]) if match else 0
                end = min(size - 1, int(match[2])) if match and match[2] else size - 1
                if start > end:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(206 if match else 200)
                if match:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Cross-Origin-Resource-Policy", "same-origin")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header(
                    "Content-Type", KINDS.get(path.suffix, "application/octet-stream")
                )
                self.send_header("Content-Length", str(end - start + 1))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                with path.open("rb") as source:
                    source.seek(start)
                    left = end - start + 1
                    while left > 0:
                        chunk = source.read(min(left, 131072))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        left -= len(chunk)

            def route(self):
                if (
                    self.headers.get("Host") not in studio.hosts
                    or len(self.headers.get_all("Host", [])) != 1
                ):
                    return None, None
                if (
                    self.headers.get("Sec-Fetch-Site") in ("cross-site", "same-site")
                    and self.headers.get("Sec-Fetch-Mode") != "navigate"
                ):
                    return None, None
                if not self.path.startswith("/") or self.path.startswith("//"):
                    return None, None
                parts = urlsplit(self.path)
                if not parts.path.startswith("/" + key + "/"):
                    return None, None
                return parts.path[len(key) + 2 :], {
                    k: v[0] for k, v in parse_qs(parts.query).items()
                }

            def body(self):
                lengths = self.headers.get_all("Content-Length", [])
                if (
                    self.headers.get("Transfer-Encoding")
                    or len(lengths) != 1
                    or not lengths[0].isdigit()
                ):
                    raise ValueError("Invalid request length")
                size = int(lengths[0])
                if size > LIMIT:
                    raise ValueError("Recording chunk too large")
                data = self.rfile.read(size)
                if len(data) != size:
                    raise ValueError("Incomplete recording chunk")
                return data

            def do_GET(self):
                path, query = self.route()
                try:
                    if path is None:
                        return self.fail(404, "Not found")
                    if path == "":
                        page = (
                            PAGE.with_name("practice.html")
                            if query.get("practice")
                            else PAGE
                        )
                        return self.send(page.read_bytes(), "text/html; charset=utf-8")
                    if path == "api/state":
                        return self.send(coach.snapshot())
                    if path == "api/headlines":
                        return self.send(coach.headlines())
                    match = re.fullmatch(f"clip/({TAKE})/([0-9]+)", path)
                    if match:
                        return self.file(coach.clip(match[1], int(match[2])))
                    match = re.fullmatch(f"take/({TAKE})", path)
                    if match:
                        found = coach.video(match[1])
                        return (
                            self.file(found)
                            if found
                            else self.fail(404, "This take is no longer on disk.")
                        )
                    match = re.fullmatch(f"voice/({TAKE})/(maya|ellis)", path)
                    if match:
                        return self.send(coach.narrate(match[1], match[2]), "audio/wav")
                    self.fail(404, "Not found")
                except (BrokenPipeError, ConnectionError):
                    pass
                except (KeyError, TypeError, ValueError, AttributeError) as error:
                    self.fail(
                        400,
                        coach.explain(error)
                        if type(error) is ValueError
                        else "Invalid request",
                    )
                except Exception as error:
                    self.fail(500, coach.explain(error))

            def do_POST(self):
                path, query = self.route()
                try:
                    if path is None:
                        return self.fail(404, "Not found")
                    if self.headers.get_all("Origin", []) != [
                        "http://" + self.headers["Host"]
                    ]:
                        return self.fail(403, "Use the studio page on this computer.")
                    data = self.body()
                    if path == "api/begin":
                        return self.send(coach.begin(json.loads(data or b"{}")))
                    if path == "api/lesson":
                        return self.send(coach.lesson(json.loads(data or b"{}")))
                    match = re.fullmatch(
                        f"api/(chunk|frames|finish|review|discard|cut|mark)/({TAKE})",
                        path,
                    )
                    if not match:
                        return self.fail(404, "Not found")
                    action, take = match.groups()
                    if action == "cut":
                        return self.send(coach.cut(take))
                    if action == "mark":
                        return self.send(coach.mark(take, json.loads(data)))
                    if action == "chunk":
                        with coach.capture_lock:
                            result = coach.chunk(take, data)
                        return self.send(result)
                    if action == "frames":
                        return self.send(
                            coach.frames(take, data, query.get("times", ""))
                        )
                    if action == "finish":
                        return self.send(coach.finish(take))
                    if action == "review":
                        return self.send(coach.request_review(take))
                    return self.send(coach.discard(take))
                except (BrokenPipeError, ConnectionError):
                    pass
                except (KeyError, TypeError, ValueError, AttributeError) as error:
                    self.fail(
                        400,
                        coach.explain(error)
                        if type(error) is ValueError
                        else "Invalid request",
                    )
                except Exception as error:
                    self.fail(500, coach.explain(error))

        try:
            self.server = Server(("127.0.0.1", port), Handler)
        except OSError:
            self.server = Server(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.hosts = {f"127.0.0.1:{self.port}", f"localhost:{self.port}"}
        self.url = f"http://127.0.0.1:{self.port}/{key}/"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def shutdown(self):
        self.server.shutdown()
        self.server.server_close()
