import array
import asyncio
import json
import logging
import math
import os
import shutil
import signal
import subprocess
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from dispatchkit import Agent

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

RECORDINGS = Path(os.path.expanduser(os.environ.get("RECORDINGS_DIR", "").strip() or "~/Desktop/Recordings"))
SCREEN = os.environ.get("RECORD_SCREEN", "").strip() or "auto"
WEBCAM = os.environ.get("RECORD_WEBCAM", "").strip() or "auto"
MIC = os.environ.get("RECORD_MIC", "").strip() or "default_input"
SYSTEM_AUDIO = os.environ.get("RECORD_SYSTEM_AUDIO", "").strip().lower() not in ("off", "0", "no", "false")
FPS = int(os.environ.get("RECORD_FPS", "").strip() or 30)
HEIGHT = int(os.environ.get("RECORD_HEIGHT", "").strip() or 1080)
PREVIEW_PORT = int(os.environ.get("PREVIEW_PORT", "").strip() or 3490)
BINARY = "gpu-screen-recorder"
FLATPAK = "com.dec05eba.gpu_screen_recorder"
CLUSTER = bytes.fromhex("1f43b675")
PREVIEW = "preview"
VIDEO_TYPES = (".mkv", ".mp4", ".mov")
PAGE = Path(__file__).resolve().parent / "ui" / "local.html"
INSTALL_HINT = (
    "This worker records with GPU Screen Recorder. Install it once in a terminal, then restart this worker: "
    "sudo flatpak remote-add --system --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo && "
    f"sudo flatpak install --system -y flathub {FLATPAK}"
)


def engine() -> list:
    if shutil.which(BINARY):
        return [BINARY]
    if shutil.which("flatpak") and subprocess.run(["flatpak", "info", FLATPAK], capture_output=True).returncode == 0:
        return ["flatpak", "run", f"--command={BINARY}", FLATPAK]
    return []


def listed(command: list, flag: str) -> list:
    try:
        out = subprocess.run([*command, flag], capture_output=True, text=True, timeout=30).stdout
    except (OSError, subprocess.TimeoutExpired):
        return []
    return [line.partition("|")[::2] for line in out.splitlines() if "|" in line]


def devices(command: list) -> dict:
    screens, cameras, mics = [], [], []
    for name, detail in listed(command, "--list-capture-options"):
        width, _, height = detail.partition("x")
        if name.startswith("/dev/"):
            if all(c["id"] != name for c in cameras):
                label = ""
                try:
                    label = (Path("/sys/class/video4linux") / Path(name).name / "name").read_text().strip()
                except OSError:
                    pass
                cameras.append({"id": name, "label": label or name})
        elif width.isdigit() and height.isdigit():
            kind = "Laptop screen" if name.lower().startswith(("edp", "lvds")) else f"Monitor {name}"
            screens.append({"id": name, "label": kind, "detail": f"{width}×{height}", "area": int(width) * int(height)})
    for name, label in listed(command, "--list-audio-devices"):
        if name == "default_input":
            mics.insert(0, {"id": name, "label": "System default microphone"})
        elif name != "default_output" and not name.endswith(".monitor"):
            mics.append({"id": name, "label": label})
    return {"screens": screens, "cameras": cameras, "mics": mics}


def recorder_pid(file: str = "") -> int:
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            argv = (entry / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        if not argv or os.path.basename(argv[0].decode(errors="ignore")) != BINARY or b"-f" not in argv:
            continue
        if file == PREVIEW and b"-o" not in argv or file != PREVIEW and b"-o" in argv and (not file or file.encode() in argv):
            return int(entry.name)
    return 0


def capture_spec(screen: str, camera: str, place: tuple = (80, 80, 20)) -> str:
    x, y, w = place
    return screen + (f"|v4l2:{camera};x={x}%;y={y}%;width={w}%;height={w}%" if camera else "")


def render_node() -> str:
    for node in sorted(Path("/dev/dri/by-path").glob("*-render")):
        try:
            vendor = (Path("/sys/class/drm") / node.resolve().name / "device" / "vendor").read_text().strip()
        except OSError:
            continue
        if vendor in ("0x1002", "0x8086"):
            return str(node)
    return ""


def viewer(node: str) -> list:
    start = ["ffmpeg", "-v", "error", "-nostdin", "-probesize", "262144", "-analyzeduration", "0", "-fflags", "nobuffer", "-flags", "low_delay"]
    end = ["-an", "-q:v", "7", "-f", "mpjpeg", "pipe:1"]
    if node:
        return [*start, "-hwaccel", "vaapi", "-hwaccel_device", node, "-hwaccel_output_format", "vaapi", "-i", "pipe:0", "-vf", "fps=12,scale_vaapi=w=960:h=540:format=nv12,hwdownload,format=nv12", *end]
    return [*start, "-threads", "2", "-i", "pipe:0", "-vf", "fps=12,scale=960:-2", *end]


def clean_env() -> dict:
    return {k: v for k, v in os.environ.items() if not k.startswith(("DISPATCH", "AGENT_", "PYTHON"))}


def saved_days() -> list:
    days = []
    folders = sorted((d for d in RECORDINGS.iterdir() if d.is_dir() and not d.name.startswith(".")), reverse=True) if RECORDINGS.is_dir() else []
    for folder in folders[:7]:
        files = sorted((f for f in folder.iterdir() if f.suffix.lower() in VIDEO_TYPES), reverse=True)
        if files:
            days.append({"date": folder.name, "files": [{"name": f.name, "bytes": f.stat().st_size} for f in files]})
    return days


def file_size(file: str) -> int:
    try:
        return os.path.getsize(file)
    except OSError:
        return 0


def size_text(size: int) -> str:
    return f"{size / 1e9:.1f} GB" if size >= 1e9 else f"{size / 1e6:.0f} MB"


def length_text(seconds: float) -> str:
    minutes = int(seconds // 60)
    return f"{minutes // 60} h {minutes % 60} min" if minutes >= 60 else f"{minutes} min" if minutes else f"{int(seconds)} s"


def recorded(rec: dict, until: float = 0) -> float:
    until = rec.get("paused_at") or until or time.time()
    return max(0, until - rec["ts"] - rec.get("paused", 0))


class Meters:
    def __init__(self):
        self.running = {}
        self.asked = 0
        self.lock = threading.Lock()

    def listen(self, key: str, device: str):
        try:
            proc = subprocess.Popen(
                ["parec", f"--device={device}", "--format=s16le", "--rate=8000", "--channels=1", "--latency-msec=40", "--client-name=Screen Recorder meter"],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            )
        except OSError:
            return
        entry = {"device": device, "proc": proc, "level": 0.0}
        self.running[key] = entry
        threading.Thread(target=self.read, args=(entry,), daemon=True).start()

    def read(self, entry: dict):
        proc = entry["proc"]
        try:
            while time.monotonic() - self.asked < 3:
                data = proc.stdout.read(640)
                if not data:
                    break
                peak = max(map(abs, array.array("h", data[: len(data) // 2 * 2])), default=0)
                now = min(1.0, max(0.0, 1 + 20 * math.log10(max(peak, 1) / 32768) / 60))
                entry["level"] = max(now, entry["level"] - 0.04)
        except (OSError, ValueError):
            pass
        finally:
            proc.kill()
            proc.wait()

    def levels(self, wanted: dict) -> dict:
        if not shutil.which("parec"):
            return {key: None for key in wanted}
        with self.lock:
            self.asked = time.monotonic()
            for key, device in wanted.items():
                entry = self.running.get(key)
                if entry and (entry["device"] != device or entry["proc"].poll() is not None):
                    entry["proc"].kill()
                    entry = self.running.pop(key, None) and None
                if device and not entry:
                    self.listen(key, device)
            return {key: round(self.running[key]["level"], 3) if key in self.running else None for key in wanted}

    def stop(self):
        with self.lock:
            for entry in self.running.values():
                entry["proc"].kill()
            self.running = {}


class Local:
    def __init__(self, agent):
        self.agent = agent
        self.meters = Meters()
        self.server = None
        self.port = 0
        self.viewing = []
        self.hold = False
        self.node = render_node()

    def start(self):
        local = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def send(self, kind: str, body: bytes):
                self.send_response(200)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def ours(self) -> bool:
                return self.headers.get("Host", "") in (f"localhost:{local.port}", f"127.0.0.1:{local.port}")

            def do_GET(self):
                if not self.ours():
                    return self.send_error(403)
                path = self.path.split("?")[0]
                if path == "/":
                    return self.send("text/html; charset=utf-8", PAGE.read_bytes())
                if path == "/state.json":
                    return self.send("application/json", json.dumps(local.agent.view()).encode())
                if path == "/levels.json":
                    mic, system = local.agent.chosen()[2:]
                    wanted = {"mic": "" if mic == "off" else "@DEFAULT_SOURCE@" if mic == "default_input" else mic, "system": "@DEFAULT_MONITOR@" if system else ""}
                    return self.send("application/json", json.dumps(local.meters.levels(wanted)).encode())
                if path == "/live.mjpg":
                    return local.stream(self)
                self.send_error(404)

            def do_POST(self):
                origin = self.headers.get("Origin", "")
                if not self.ours() or origin not in (f"http://localhost:{local.port}", f"http://127.0.0.1:{local.port}") or self.path != "/do":
                    return self.send_error(403)
                try:
                    body = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 4096)) or b"{}")
                    text = asyncio.run_coroutine_threadsafe(local.agent.locked(str(body.get("text", ""))), local.agent.loop).result(timeout=300)
                except Exception as e:
                    text = f"That did not work: {e}"
                self.send("application/json", json.dumps({"text": text, **local.agent.view()}).encode())

        try:
            self.server = ThreadingHTTPServer(("127.0.0.1", PREVIEW_PORT), Handler)
        except OSError as e:
            logger.warning("the local page is off: port %s is taken (%s)", PREVIEW_PORT, e)
            return
        self.server.daemon_threads = True
        self.port = PREVIEW_PORT
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def stop(self):
        self.end_viewing()
        self.meters.stop()
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()

    def watched(self) -> bool:
        return any(proc.poll() is None for proc in self.viewing)

    def end_viewing(self):
        procs, self.viewing = self.viewing, []
        for proc in procs:
            if proc.poll() is None:
                proc.kill()
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            pid = recorder_pid(PREVIEW)
            if not pid:
                break
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
            time.sleep(0.1)
        for proc in procs:
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass

    def feed(self, file: str, proc):
        try:
            with open(file, "rb") as f:
                head = f.read(1 << 20)
                first = head.find(CLUSTER)
                if first <= 0:
                    return
                proc.stdin.write(head[:first])
                at = max(first, os.path.getsize(file) - (1 << 19))
                f.seek(at)
                chunk = f.read(1 << 20)
                found = chunk.find(CLUSTER)
                f.seek(at + found if found >= 0 else first)
                while proc.poll() is None and (self.agent.state.get("rec") or {}).get("file") == file:
                    data = f.read(1 << 16)
                    if data:
                        proc.stdin.write(data)
                        proc.stdin.flush()
                    else:
                        time.sleep(0.04)
        except (OSError, ValueError):
            pass
        finally:
            try:
                proc.stdin.close()
            except OSError:
                pass

    def open_view(self, node: str, camera: str) -> list:
        agent = self.agent
        rec = agent.state.get("rec")
        if rec:
            proc = subprocess.Popen(viewer(node), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            threading.Thread(target=self.feed, args=(rec["file"], proc), daemon=True).start()
            return [proc]
        screen = agent.chosen()[0]
        source = subprocess.Popen(
            [*agent.command, "-w", capture_spec(screen, camera, agent.place()), "-s", "960x540", "-f", "15", "-fm", "cfr", "-low-power", "yes", "-k", "h264", "-keyint", "1", "-q", "medium", "-c", "mkv", "-ffmpeg-opts", "flush_packets=1;cluster_time_limit=100"],
            env=clean_env(), cwd=str(Path.home()), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True,
        )
        proc = subprocess.Popen(viewer(node), stdin=source.stdout, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        source.stdout.close()
        return [proc, source]

    def stream(self, handler):
        agent = self.agent
        if self.hold or not agent.command:
            return handler.send_error(503)
        self.end_viewing()
        rec = agent.state.get("rec")
        screen, camera = agent.chosen()[:2]
        if not rec and not screen:
            return handler.send_error(503)
        cameras = [camera, ""] if camera and not rec else [""]
        nodes = [self.node, ""] if self.node else [""]
        for cam in cameras:
            for node in nodes:
                if self.hold:
                    return handler.send_error(503)
                procs = self.open_view(node, cam)
                self.viewing = procs
                sent = False
                try:
                    while True:
                        data = procs[0].stdout.read1(1 << 16)
                        if not data:
                            break
                        if not sent:
                            handler.send_response(200)
                            handler.send_header("Content-Type", "multipart/x-mixed-replace;boundary=ffmpeg")
                            handler.send_header("Cache-Control", "no-store")
                            handler.end_headers()
                            sent = True
                        handler.wfile.write(data)
                except OSError:
                    pass
                finally:
                    if self.viewing is procs:
                        self.end_viewing()
                if sent:
                    if node != nodes[0]:
                        self.node = ""
                    return
        handler.send_error(503)


class ScreenRecorder(Agent):
    async def setup(self):
        self.child = None
        self.log = None
        self.loop = asyncio.get_running_loop()
        self.local = Local(self)
        self.found = {"screens": [], "cameras": [], "mics": []}
        self.found_at = 0.0
        self.command = await asyncio.to_thread(engine)
        if not self.command:
            self.needs_setup(["GPU Screen Recorder"], INSTALL_HINT)
            return
        self.clear_needs_setup()
        await asyncio.to_thread(self.look)
        rec = self.state.get("rec")
        if rec and not recorder_pid(rec["file"]):
            self.finish("the recorder restarted")
        self.local.start()
        self.say_status()
        logger.info("screen recorder ready | saving to %s | %s fps", RECORDINGS, FPS)

    def show_state(self, state: str):
        if self._remote is not None and getattr(self._remote, "_state", None) != state:
            self._remote.set_state(state)

    def look(self, force: bool = False):
        if force or time.monotonic() - self.found_at > 20:
            self.found = devices(self.command)
            self.found_at = time.monotonic()

    def chosen(self) -> tuple:
        choice = self.state.get("choice") or {}
        screens = [s["id"] for s in sorted(self.found["screens"], key=lambda s: -s["area"])]
        cameras = [c["id"] for c in self.found["cameras"]]
        mics = [m["id"] for m in self.found["mics"]]
        screen = choice.get("screen") or SCREEN
        if screen not in screens:
            screen = screens[0] if screens else ""
        camera = choice.get("webcam") or WEBCAM
        if camera != "off" and camera not in cameras:
            camera = cameras[0] if cameras else "off"
        mic = choice.get("mic") or MIC
        if mic != "off" and mic not in mics:
            mic = "default_input"
        return screen, "" if camera == "off" else camera, mic, bool(choice.get("system", SYSTEM_AUDIO))

    def place(self) -> tuple:
        try:
            x, y, w = (int(v) for v in (self.state.get("choice") or {}).get("cam") or (80, 80, 20))
        except (TypeError, ValueError):
            x, y, w = 80, 80, 20
        w = min(max(w, 8), 60)
        return min(max(x, 0), 100 - w), min(max(y, 0), 100 - w), w

    def view(self) -> dict:
        if self.command and not self.state.get("rec"):
            self.look()
        rec = self.state.get("rec")
        screen, camera, mic, system = self.chosen()
        return {
            "recording": bool(rec),
            "paused": bool(rec and rec.get("paused_at")),
            "elapsed": recorded(rec) if rec else 0,
            "started_at": rec["started_at"] if rec else None,
            "file": rec["file"] if rec else None,
            "folder": str(RECORDINGS),
            "screens": [{k: s[k] for k in ("id", "label", "detail")} for s in self.found["screens"]],
            "cameras": self.found["cameras"],
            "mics": self.found["mics"],
            "choice": {"screen": screen, "webcam": camera or "off", "mic": mic, "system": system, "cam": list(self.place())},
            "watched": self.local.watched(),
            "days": saved_days(),
        }

    def say_status(self):
        rec = self.state.get("rec")
        view = {
            "state": "recording" if rec else "idle",
            "folder": str(RECORDINGS),
            "started_at": rec["started_at"] if rec else None,
            "file": rec["file"] if rec else None,
            "page": f"http://localhost:{self.local.port}/" if self.local.port else "",
        }
        if view != self.state.get("shown"):
            self.state["shown"] = view
            self.save_state()
            self.record("status", view, title=f"Recording since {rec['started_at'][11:16]}" if rec else "Not recording")

    def launch(self, file: str, screen: str, camera: str, mic: str, system: bool):
        cmd = [*self.command, "-w", capture_spec(screen, camera, self.place()), "-s", f"{int(HEIGHT * 16 / 9)}x{HEIGHT}", "-f", str(FPS), "-fm", "cfr", "-low-power", "yes", "-k", "h264", "-keyint", "1", "-q", "high", "-c", "mkv", "-ffmpeg-opts", "flush_packets=1;cluster_time_limit=100"]
        audio = (["default_output"] if system else []) + ([] if mic == "off" else [mic if mic.startswith("default_") else f"device:{mic}"])
        if audio:
            cmd += ["-ac", "aac", "-a", "|".join(audio)]
        cmd += ["-o", file]
        if shutil.which("systemd-run") and os.environ.get("XDG_RUNTIME_DIR"):
            cmd = ["systemd-run", "--user", "--scope", "--quiet", "--collect", f"--unit=dispatcher-screen-recorder-{time.time_ns()}", *cmd]
        env = clean_env()
        self.close_child()
        self.log = open(Path(self.config.data_dir) / "recorder.log", "w")
        self.child = subprocess.Popen(cmd, env=env, cwd=str(Path.home()), stdin=subprocess.DEVNULL, stdout=self.log, stderr=subprocess.STDOUT, start_new_session=True)

    def close_child(self):
        if self.child is not None and self.child.poll() is None:
            self.child.kill()
        self.child = None
        if self.log:
            self.log.close()
            self.log = None

    def last_log_line(self) -> str:
        try:
            lines = [line.strip() for line in (Path(self.config.data_dir) / "recorder.log").read_text(errors="ignore").splitlines() if "error" in line.lower()]
        except OSError:
            lines = []
        return lines[-1][:300] if lines else ""

    async def begin(self, file: str, screen: str, camera: str, mic: str, system: bool) -> bool:
        self.launch(file, screen, camera, mic, system)
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline and self.child.poll() is None and not file_size(file):
            await asyncio.sleep(0.25)
        if file_size(file) and self.child.poll() is None:
            return True
        await self.halt(file)
        return False

    async def start(self) -> str:
        if not self.command:
            return INSTALL_HINT
        if self.state.get("rec"):
            return "Already recording. " + self.status_text()
        self.local.hold = True
        try:
            await asyncio.to_thread(self.local.end_viewing)
            if recorder_pid():
                return "A recording is already running on this computer, started outside this worker."
            await asyncio.to_thread(self.look, True)
            screen, camera, mic, system = self.chosen()
            if not screen:
                return "No screen was found to record."
            now = datetime.now()
            folder = RECORDINGS / now.strftime("%Y-%m-%d")
            folder.mkdir(parents=True, exist_ok=True)
            file = str(folder / f"{now.strftime('%H-%M-%S')}.mkv")
            note = ""
            ok = await self.begin(file, screen, camera, mic, system)
            if not ok and camera:
                camera = ""
                note = " The webcam could not be used (another program may have it), so this one is without it."
                ok = await self.begin(file, screen, camera, mic, system)
        finally:
            self.local.hold = False
        if not ok:
            why = self.last_log_line()
            return "The recording did not start." + (f" The recorder said: {why}" if why else f" Its output is in {Path(self.config.data_dir) / 'recorder.log'}.")
        self.state["rec"] = {"started_at": now.isoformat(timespec="seconds"), "ts": time.time(), "file": file, "screen": screen, "webcam": bool(camera), "mic": mic != "off", "system": system}
        self.save_state()
        self.say_status()
        self.show_state("working")
        parts = [screen] + (["webcam"] if camera else []) + (["microphone"] if mic != "off" else []) + (["computer sound"] if system else [])
        logger.info("recording %s to %s", ", ".join(parts), file)
        return f"Recording {', '.join(parts)}. Saving to {file}.{note}"

    async def halt(self, file: str):
        pid = recorder_pid(file)
        for sig, wait in ((signal.SIGINT, 20), (signal.SIGTERM, 5), (signal.SIGKILL, 3)):
            if not pid or not recorder_pid(file):
                break
            try:
                os.kill(pid, sig)
            except OSError:
                break
            deadline = time.monotonic() + wait
            while time.monotonic() < deadline and recorder_pid(file):
                await asyncio.sleep(0.1)
        if self.child is not None:
            try:
                await asyncio.to_thread(self.child.wait, 5)
            except subprocess.TimeoutExpired:
                pass
        self.close_child()

    async def stop(self) -> str:
        rec = self.state.get("rec")
        if not rec:
            return "Not recording."
        await self.halt(rec["file"])
        saved = self.finish()
        self.show_state("idle")
        return f"Stopped. Saved {saved}." if saved else "Stopped, but no recording file was found."

    async def pause(self, on: bool) -> str:
        rec = self.state.get("rec")
        if not rec:
            return "Not recording."
        if bool(rec.get("paused_at")) == on:
            return "Already paused." if on else "Not paused."
        pid = recorder_pid(rec["file"])
        if not pid:
            return "The recorder is not running."
        os.kill(pid, signal.SIGUSR2)
        if on:
            rec["paused_at"] = time.time()
        else:
            rec["paused"] = rec.get("paused", 0) + time.time() - rec.pop("paused_at")
        self.save_state()
        return f"Paused at {length_text(recorded(rec))}. Nothing is being recorded." if on else "Recording again."

    def finish(self, note: str = "") -> str:
        rec = self.state.pop("rec", None)
        if not rec:
            return ""
        self.save_state()
        self.say_status()
        file = Path(rec["file"])
        if not file.is_file():
            return ""
        stat = file.stat()
        ended = stat.st_mtime if note else time.time()
        seconds = recorded(rec, ended)
        self.record(
            "recording",
            {
                "date": file.parent.name,
                "file": file.name,
                "path": str(file),
                "started_at": rec["started_at"],
                "ended_at": datetime.fromtimestamp(ended).isoformat(timespec="seconds"),
                "seconds": int(seconds),
                "bytes": stat.st_size,
                "screen": rec.get("screen", ""),
                "webcam": rec.get("webcam", False),
                "mic": rec.get("mic", False),
                "system": rec.get("system", False),
                "note": note,
            },
            title=f"{file.parent.name} · {file.name} · {length_text(seconds)} · {size_text(stat.st_size)}" + (f" · {note}" if note else ""),
        )
        return str(file)

    async def choose(self, key: str, value: str) -> str:
        await asyncio.to_thread(self.look, True)
        names = {"screen": self.found["screens"], "webcam": self.found["cameras"], "mic": self.found["mics"]}
        choice = dict(self.state.get("choice") or {})
        if key == "camera":
            if self.state.get("rec"):
                return "Stop the recording to move the webcam."
            try:
                choice["cam"] = [int(float(v)) for v in value.split()][:3]
                assert len(choice["cam"]) == 3
            except (ValueError, AssertionError):
                return "Use `camera <left> <top> <size>`, each a percent of the picture."
            self.state["choice"] = choice
            self.save_state()
            x, y, w = self.place()
            return f"Webcam at {x}% across, {y}% down, {w}% wide."
        if key == "system":
            choice["system"] = value.lower() in ("on", "yes", "true", "1")
        elif key in names:
            match = next((d["id"] for d in names[key] if value.lower() in (d["id"].lower(), d["label"].lower())), "")
            if not match and not (value.lower() == "off" and key != "screen"):
                return f"There is no {key} called {value}. Choices: " + ", ".join(d["id"] for d in names[key]) + ("" if key == "screen" else ", off") + "."
            choice[key] = match or "off"
        else:
            return "You can set `screen`, `webcam`, `mic` or `system`."
        before = self.chosen()
        self.state["choice"] = choice
        self.save_state()
        if self.chosen() == before:
            return "Already set that way."
        if not self.state.get("rec"):
            return "Set. The next recording uses it."
        await self.stop()
        return "Switched. The recording before the switch is saved as its own file. " + await self.start()

    def status_text(self) -> str:
        rec = self.state.get("rec")
        if not rec:
            return f"Not recording. Recordings are saved by date in {RECORDINGS}."
        return f"{'Paused at' if rec.get('paused_at') else 'Recording for'} {length_text(recorded(rec))}, {size_text(file_size(rec['file']))} so far, into {rec['file']}."

    async def observe(self):
        if not self.command:
            return None
        rec = self.state.get("rec")
        if rec and not recorder_pid(rec["file"]):
            self.close_child()
            saved = self.finish("stopped by itself")
            self.alert("Recording stopped by itself", {"file": saved, "reason": self.last_log_line(), "hint": "Press Record to start again."}, level="error")
        self.show_state("working" if self.state.get("rec") else "idle")
        return None

    async def think(self, observation):
        return None

    async def act(self, decision):
        return None

    async def handle(self, text: str) -> str:
        words = text.strip().split(None, 1)
        verb = words[0].lower() if words else ""
        if verb in ("record", "start", "rec", "go"):
            return await self.start()
        if verb in ("stop", "end"):
            return await self.stop()
        if verb in ("pause", "resume", "unpause", "continue"):
            return await self.pause(verb == "pause")
        if verb == "status":
            return self.status_text()
        if verb in ("screen", "webcam", "mic", "system", "camera") and len(words) == 2:
            return await self.choose(verb, words[1].strip())
        return "Commands: `record`, `pause`, `resume`, `stop`, `status`, `screen <name>`, `webcam <name|off>`, `mic <name|off>`, `system on|off`, `camera <left> <top> <size>`. " + self.status_text()

    async def locked(self, text: str) -> str:
        async with self._work_lock:
            return await self.handle(text)

    async def on_command(self, command):
        return await self.handle(str(command.get("text", "")))

    async def teardown(self):
        if self.state.get("rec"):
            await self.stop()
        self.local.stop()
        self.close_child()


if __name__ == "__main__":
    asyncio.run(ScreenRecorder().run())
