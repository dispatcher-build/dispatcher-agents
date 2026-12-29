import os
import queue
import re
import ipaddress
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit


def destination(config):
    base = config.get("server", "").strip()
    key = config.get("key", "").strip()
    invalid = "Check the RTMP server and stream key."
    try:
        url = urlsplit(base)
        port = url.port
    except ValueError:
        raise ValueError(invalid) from None
    if (
        url.scheme not in ("rtmp", "rtmps")
        or not url.hostname
        or "@" in url.netloc
        or not re.fullmatch(r"[a-zA-Z0-9.-]+(:[0-9]+)?", url.netloc)
        or port == 0
        or url.query
        or url.fragment
        or not key
        or len(base + key) > 4096
        or any(c.isspace() or ord(c) < 32 or c in ("#", chr(92)) for c in base + key)
    ):
        raise ValueError(invalid)
    try:
        addresses = socket.getaddrinfo(
            url.hostname, port or 1935, type=socket.SOCK_STREAM
        )
    except OSError:
        raise ValueError("Stream server name could not be resolved.") from None
    for result in addresses:
        ip = ipaddress.ip_address(result[4][0])
        if not ip.is_global or ip.is_multicast:
            if not (
                os.environ.get("STUDIO_LOCAL_RTMP") == "1"
                and url.hostname == "127.0.0.1"
                and ip.is_loopback
            ):
                raise ValueError("Choose a public stream server.")
    return base.rstrip("/") + "/" + key.lstrip("/")


class Broadcast:
    def __init__(self, target):
        self.items = queue.Queue(maxsize=12)
        self.state = "Connecting"
        self.last = time.monotonic()
        self.closed = False
        self.proc = subprocess.Popen(
            [sys.executable, str(Path(__file__).resolve())],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=0x08000000 if os.name == "nt" else 0,
        )
        self.proc.stdin.write((target + "\n").encode())
        self.proc.stdin.flush()
        for work in (self.feed, self.watch):
            threading.Thread(target=work, daemon=True).start()

    def watch(self):
        try:
            if self.proc.stdout.readline() == b"live\n":
                self.state = "Sending"
            self.proc.wait()
        finally:
            self.state = "Stopped" if self.closed else "Disconnected"
            self.proc.stdout.close()

    def feed(self):
        try:
            with self.proc.stdin as pipe:
                while True:
                    data = self.items.get(timeout=12)
                    if data is None:
                        return
                    pipe.write(data)
                    pipe.flush()
        except (OSError, queue.Empty):
            self.abort()

    def abort(self):
        if self.proc.poll() is None:
            self.proc.kill()
        if not self.closed:
            self.state = "Disconnected"

    def push(self, data):
        if self.proc.poll() is None and not self.closed:
            self.last = time.monotonic()
            try:
                self.items.put_nowait(data)
            except queue.Full:
                self.abort()
        return self.state

    def stop(self):
        self.closed = True
        try:
            self.items.put_nowait(None)
        except queue.Full:
            self.abort()
        if self.proc.poll() is None:
            timer = threading.Timer(4, self.abort)
            timer.daemon = True
            timer.start()


def publish():
    import av
    from fractions import Fraction

    pipe = sys.stdin.buffer
    address = pipe.readline().decode().strip()

    class Reader:
        def read(self, size):
            return pipe.read1(size)

    options = {"flvflags": "no_duration_filesize"}
    if address.startswith("rtmps://"):
        import certifi

        options.update(tls_verify="1", ca_file=certifi.where())
    with (
        av.open(
            Reader(),
            format="webm",
            options={"probesize": "32768", "analyzeduration": "250000"},
        ) as source,
        av.open(address, "w", format="flv", timeout=(8, 6), options=options) as output,
    ):
        video = output.add_stream("libx264", rate=30)
        (
            video.codec_context.width,
            video.codec_context.height,
            video.codec_context.pix_fmt,
        ) = 1280, 720, "yuv420p"
        video.codec_context.bit_rate = 3500000
        video.codec_context.options = {
            "preset": "veryfast",
            "tune": "zerolatency",
            "x264-params": "keyint=60:min-keyint=60:scenecut=0:vbv-maxrate=3500:vbv-bufsize=7000",
        }
        audio = output.add_stream("aac", rate=48000)
        audio.codec_context.layout = "stereo"
        audio.codec_context.bit_rate = 128000
        last = -1
        sent = False
        next_sample = 0
        for frame in source.decode():
            if isinstance(frame, av.VideoFrame):
                stamp = round(frame.time * 30)
                if stamp <= last:
                    continue
                last = stamp
                frame.pts = stamp
                frame.time_base = Fraction(1, 30)
                encoder = video
            else:
                frame.pts = max(next_sample, round(frame.time * frame.sample_rate))
                next_sample = frame.pts + frame.samples
                frame.time_base = Fraction(1, frame.sample_rate)
                encoder = audio
            for packet in encoder.encode(frame):
                output.mux(packet)
                if not sent and encoder == video:
                    print("live", flush=True)
                    sent = True
        for encoder in (audio, video):
            for packet in encoder.encode(None):
                output.mux(packet)


if __name__ == "__main__":
    publish()
