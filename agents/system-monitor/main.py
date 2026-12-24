import asyncio
import json
import logging
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import psutil
from dispatchkit import Agent

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

MEMORY_ALERT = float(os.environ.get("MEMORY_ALERT_PERCENT", "").strip() or 75)
SWAP_ALERT = float(os.environ.get("SWAP_ALERT_PERCENT", "").strip() or 30)
MEMORY_URGENT = max(90.0, MEMORY_ALERT + 5)
SWAP_URGENT = max(60.0, SWAP_ALERT + 10)
STALL_URGENT = 10.0
CALM_MARGIN = 5.0
REPEAT_SECONDS = 3600
SETTLE_SECONDS = 180
CLAUDE_RECENT_SECONDS = 900
CLAUDE_BUSY_CORE_PERCENT = 3
GRACE_SECONDS = 6
HEARTBEAT_SECONDS = 60
DOWN_WAIT_SECONDS = 12
USER_ROWS = 10
SWEEP_SECONDS = 60
WORKERS_HEARTBEAT_SECONDS = 600
BASES_SECONDS = 600
QUIET_HOURS = 24
SUMMARY_OVER = 3
UNIT = "dispatcher-remote@{}.service"
UUID = re.compile(r"^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$")
TONES = ("bad", "warn", "ok", "off")
LEVELS = ("ok", "early", "urgent")
PLATFORM_URL = os.environ.get("DISPATCHKIT_REMOTE_URL", "").strip().rstrip("/")
PLATFORM_TOKEN = os.environ.get("DISPATCHKIT_TOKEN", "").strip()
OWN_ID = os.environ.get("AGENT_ID", "").strip()

OS = "windows" if os.name == "nt" else "mac" if sys.platform == "darwin" else "linux"
SWAP_FIXED = OS != "mac"
HOME = os.path.expanduser("~").replace("\\", "/")
NCPU = psutil.cpu_count() or 1
MB = 1024 * 1024
UID = os.getuid() if hasattr(os, "getuid") else None
GONE = (psutil.STATUS_ZOMBIE, psutil.STATUS_DEAD)
SAME_START = 1.0

APPS = [
    (r"/usr/share/code/|/visual studio code\.app/|/microsoft vs code/", "VS Code"),
    (r"/claude-desktop/|/claude\.app/|/anthropicclaude/", "Claude desktop app"),
    (r"/firefox(-bin|-esr)?(\.exe)?$|/firefox/|/firefox\.app/", "Firefox"),
    (r"/(google-)?chrome(/|$)|/google chrome\.app/|/google/chrome/", "Google Chrome"),
    (r"/brave", "Brave"),
    (r"/chromium", "Chromium"),
    (r"/microsoft edge\.app/|/microsoft/edge/", "Microsoft Edge"),
    (r"/safari\.app/", "Safari"),
    (r"/slack/|/slack\.app/", "Slack"),
    (r"/\.mount_dispat[^/]*/|/\.config/dispatcher/|/dispatcher\.app/|/programs/dispatcher/"
     r"|/application support/dispatcher/|/appdata/roaming/dispatcher/", "Dispatcher"),
    (r"/cosmic-term$", "Terminal"),
    (r"/cosmic-files$", "Files"),
    (r"/cosmic-edit$", "Text Editor"),
    (r"/cosmic-store$", "COSMIC Store"),
    (r"/cosmic-player$", "Media Player"),
    (r"/cosmic-settings$", "Settings"),
]
APPS = [(re.compile(p), n) for p, n in APPS]
COSMIC_APPS = {"Terminal", "Files", "Text Editor", "COSMIC Store", "Media Player", "Settings"}

AGENT_EXE = re.compile(r"/claude-code/|/claude_agent_sdk/_bundled/claude(\.exe)?$|/native-binary/claude(\.exe)?$"
                       r"|/\.local/share/claude/versions/")
DEV_CMD = re.compile(r"(^|[/ ])(npm|pnpm|yarn|bun)(-cli\.js|\.cjs|\.js|\.cmd)? (run )?(dev|start|serve)\b"
                     r"|(^|[/ ])(next dev|next-server|vite(\.js)?|webpack(\.js)? serve|nodemon(\.js)?|turbo dev)( |$)"
                     r"|uvicorn .*--reload")
SHELLS = {"bash", "sh", "zsh", "fish", "dash", "cmd", "powershell", "pwsh"}

DESKTOP_LINUX = re.compile(
    r"^(cosmic-|pop-launcher|pop-shell|pop-system|gnome-shell|gnome-session|gsd-|mutter|plasmashell|kwin|ksmserver"
    r"|kded|Xorg|Xwayland|pipewire|wireplumber|pulseaudio|dbus|systemd|\(sd-pam\)|gnome-keyring|gcr-ssh|ssh-agent"
    r"|xdg-|ibus|gvfs|greetd|gdm|sddm|at-spi|dconf-service|bwrap$)")
DESKTOP_CGROUP = re.compile(
    r"/session\.slice/|/init\.scope|/app\.slice/(cosmic-|com\.system76|dconf|gcr-|gnome-keyring"
    r"|org\.freedesktop|xdg-)|dbus-:")
DESKTOP_MAC = {"finder", "dock", "windowserver", "loginwindow", "systemuiserver", "controlcenter",
               "notificationcenter", "spotlight", "launchd"}
DESKTOP_WINDOWS = {"explorer", "dwm", "sihost", "shellexperiencehost", "startmenuexperiencehost", "searchhost",
                   "searchapp", "runtimebroker", "taskhostw", "ctfmon", "fontdrvhost", "textinputhost",
                   "applicationframehost", "winlogon", "csrss", "lsass", "services", "svchost", "smss", "wininit"}

SYSTEM, DESKTOP, DOCKER = "System services", "Desktop", "Docker containers"
AGENTS, DEV = "Claude Code agents", "Local dev servers"
ME = "This monitor"
HOSTS_ME = "this monitor runs inside it"
WHY = {
    SYSTEM: "belongs to the system, not to you",
    DESKTOP: "your desktop session needs it",
    DOCKER: "managed by Docker; stop it with docker compose instead",
    ME: "this is the monitor itself",
}


def soft(read, default=""):
    try:
        return read()
    except (psutil.AccessDenied, OSError, ValueError, SystemError):
        return default


def slashes(text: str) -> str:
    return text.replace("\\", "/") if OS == "windows" else text


def bare(name: str) -> str:
    low = name.lower()
    return low[:-4] if low.endswith(".exe") else low


ME_USER = soft(psutil.Process().username)


@dataclass
class Totals:
    cpu: float = 0.0
    mem_used: int = 0
    mem_total: int = 1
    swap_used: int = 0
    swap_total: int = 0
    stall: float = 0.0
    pressure: str = ""

    @property
    def mem(self):
        return 100 * self.mem_used / self.mem_total

    @property
    def swap(self):
        return 100 * self.swap_used / self.swap_total if self.swap_total else 0.0


def mac_pressure() -> str:
    try:
        out = subprocess.run(["sysctl", "-n", "kern.memorystatus_vm_pressure_level"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
    return {"2": "warn", "4": "critical"}.get(out.strip(), "")


class TotalsReader:
    def __init__(self):
        psutil.cpu_percent(interval=None)

    def read(self) -> Totals:
        t = Totals(cpu=psutil.cpu_percent(interval=None))
        memory = psutil.virtual_memory()
        t.mem_total = memory.total or 1
        t.mem_used = memory.total - memory.available
        swap = soft(psutil.swap_memory, None)
        if swap:
            t.swap_total, t.swap_used = swap.total, swap.used
        if OS == "linux":
            try:
                t.stall = float(re.search(r"some avg10=([\d.]+)", Path("/proc/pressure/memory").read_text())[1])
            except (OSError, TypeError):
                pass
        elif OS == "mac":
            t.pressure = mac_pressure()
        return t


@dataclass
class Proc:
    pid: int
    ppid: int
    start: float
    name: str
    mine: bool = False
    ram: int = 0
    swap: int = 0
    cpu: float = 0.0
    exe: str = ""
    cmd: str = ""
    cwd: str = ""
    cgroup: str = ""
    group: str = ""
    unit: str = ""
    protected: str = ""
    kids: list = field(default_factory=list)

    @property
    def id(self):
        return (self.pid, self.start)

    @property
    def total(self):
        return self.ram + self.swap


@dataclass
class Unit:
    key: str
    name: str
    group: str
    procs: list = field(default_factory=list)
    protected: str = ""
    ports: list = field(default_factory=list)

    ram = property(lambda s: sum(p.ram for p in s.procs))
    swap = property(lambda s: sum(p.swap for p in s.procs))
    cpu = property(lambda s: sum(p.cpu for p in s.procs))
    total = property(lambda s: s.ram + s.swap)


class Group(Unit):
    def __init__(self, name):
        super().__init__("g:" + name, name, name)
        self.units = {}


def linux_status(pid: int):
    text = Path(f"/proc/{pid}/status").read_text()

    def kb(key):
        i = text.find(key)
        return int(text[i + len(key):].split()[0]) * 1024 if i >= 0 else 0

    return int(text.split("\nUid:", 1)[1].split()[0]), kb("RssAnon:"), kb("VmSwap:")


def is_docker(p: Proc, exe: str) -> bool:
    return ("docker" in p.cgroup or bare(p.name).startswith(("docker", "containerd", "com.docker"))
            or "/docker.app/" in exe or "/docker/docker/" in exe)


def desktop_protected(p: Proc, app: str, exe: str) -> bool:
    if OS == "linux":
        if app in COSMIC_APPS:
            return False
        return bool(DESKTOP_LINUX.match(os.path.basename(p.exe) or p.name) or DESKTOP_LINUX.match(p.name)
                    or DESKTOP_CGROUP.search(p.cgroup))
    if OS == "mac":
        inside_system = exe.startswith(("/system/", "/usr/libexec/", "/usr/sbin/", "/sbin/"))
        return bare(p.name) in DESKTOP_MAC or (inside_system and "/applications/" not in exe)
    return bare(p.name) in DESKTOP_WINDOWS or "/windows/systemapps/" in exe


def folder_label(cwd: str) -> str:
    m = re.search(r"/([^/]+)\.worktrees/([^/]+)", cwd)
    if m:
        return f"{m[2]} ({m[1]})"
    if cwd in ("", "/", HOME) or re.fullmatch(r"[A-Za-z]:/?", cwd):
        return ""
    return cwd.replace(HOME + "/", "").rsplit("/Desktop/", 1)[-1].replace("Desktop/", "", 1)


def app_from_cgroup(cgroup: str) -> str:
    m = re.search(r"/app-([^/]+?)(@[^/]*)?(-\d+)?\.(service|scope)$", cgroup)
    if not m:
        return ""
    name = re.sub(r"^(flatpak|gnome)-", "", m[1].replace("\\x2d", "-"))
    return name.split(".")[-1].replace("-", " ").strip().capitalize()


def app_name(p: Proc) -> str:
    if OS == "mac":
        m = re.search(r"/([^/]+)\.app/", p.exe)
        if m:
            return m[1]
    if OS == "linux":
        return app_from_cgroup(p.cgroup)
    return p.name[:-4] if p.name.lower().endswith(".exe") else ""


class Scanner:
    def __init__(self):
        self._ticks = {}
        self._when = 0.0
        self._static = {}
        self.clock = time.time()
        self.procs = {}
        self.groups = []
        self.above = set()
        self.busy = set()

    def _load(self):
        now = time.monotonic()
        dt = now - self._when
        self.clock = time.time()
        procs, static, ticks = {}, {}, {}
        for proc in psutil.process_iter():
            try:
                with proc.oneshot():
                    ppid = proc.ppid()
                    if OS == "linux" and (ppid == 2 or proc.pid == 2):
                        continue
                    if proc.status() in GONE:
                        continue
                    p = Proc(proc.pid, ppid, proc.create_time(), proc.name())
                    if OS == "linux":
                        uid, p.ram, p.swap = linux_status(p.pid)
                        p.mine = uid == UID
                    else:
                        memory = soft(proc.memory_info, None)
                        p.ram = int(getattr(memory, "private", 0) or getattr(memory, "rss", 0) or 0)
                        p.mine = soft(lambda: proc.uids().real, -1) == UID if UID is not None else bool(ME_USER) and soft(proc.username) == ME_USER
                    times = soft(proc.cpu_times, None)
                    used = times.user + times.system if times else 0.0
                    old = self._static.get(p.pid)
                    if old and abs(old[0] - p.start) < SAME_START and old[1] == p.name:
                        p.exe, p.cmd, p.cwd, p.cgroup = old[2:]
                    else:
                        p.exe = slashes(soft(proc.exe) or "")
                        p.cmd = slashes(" ".join(soft(proc.cmdline, None) or [])).strip()
                        p.cwd = slashes(soft(proc.cwd) or "")
                        p.cgroup = soft(Path(f"/proc/{p.pid}/cgroup").read_text).strip() if OS == "linux" else ""
            except (psutil.Error, OSError, ValueError, IndexError):
                continue
            if self.clock - p.start > 5:
                static[p.pid] = (p.start, p.name, p.exe, p.cmd, p.cwd, p.cgroup)
            ticks[p.pid] = (p.start, used)
            last = self._ticks.get(p.pid)
            if self._when and last and abs(last[0] - p.start) < SAME_START and dt > 0:
                p.cpu = max(0.0, 100 * (used - last[1]) / dt / NCPU)
            procs[p.pid] = p
        for p in procs.values():
            up = procs.get(p.ppid)
            if up is not None and up is not p and up.start <= p.start + SAME_START:
                up.kids.append(p)
            else:
                p.ppid = -1
        self._ticks, self._static, self._when = ticks, static, now
        self.procs = procs

    def age(self, p: Proc) -> float:
        return max(0.0, self.clock - p.start)

    def _place(self, p: Proc):
        up = self.procs.get(p.ppid)
        exe = p.exe.lower()
        app = next((n for rx, n in APPS if rx.search(exe)), "")
        if p.pid == os.getpid() or (up and up.group == ME):
            p.group, p.unit, p.protected = ME, ME, WHY[ME]
            return
        if is_docker(p, exe):
            p.group = p.unit = DOCKER
        elif not p.mine:
            p.group = p.unit = SYSTEM
        elif desktop_protected(p, app, exe):
            p.group = p.unit = DESKTOP
        if p.group:
            p.protected = WHY[p.group]
            return
        parent = up if up and not up.protected else None
        inside = parent.group if parent else ""
        if inside == DEV:
            p.group, p.unit = DEV, parent.unit
        elif bare(p.name) not in SHELLS and DEV_CMD.search(p.cmd):
            p.group, p.unit = DEV, "dev:" + (folder_label(p.cwd) or f"process {p.pid}")
        elif inside == AGENTS:
            p.group, p.unit = AGENTS, parent.unit
        elif AGENT_EXE.search(exe):
            p.group, p.unit = AGENTS, f"agent:{p.pid}"
        elif app:
            p.group = p.unit = app
        elif parent:
            p.group, p.unit = parent.group, parent.unit
        else:
            name = "Dispatcher" if bare(p.name) == "dispatcher" or "/dispatcher-remote" in p.cgroup else app_name(p)
            p.group = p.unit = name or p.name

    def _agent_name(self, u: Unit) -> str:
        root = u.procs[0]
        src, p = "", self.procs.get(root.ppid)
        while p and not src:
            src = {"VS Code": "VS Code", "Dispatcher": "Dispatcher", "Claude desktop app": "Claude app", "Terminal": "terminal"}.get(p.group, "")
            p = self.procs.get(p.ppid)
        return " · ".join(x for x in (folder_label(root.cwd) or "home folder", src and "from " + src) if x)

    def _read_ports(self, dev):
        self.busy = set()
        if dev is None:
            return
        owner = {p.pid: u for u in dev.units.values() for p in u.procs}
        try:
            found = [(c.pid, c) for c in psutil.net_connections(kind="tcp")]
        except (psutil.Error, OSError, RuntimeError):
            found = []
            for pid in owner:
                try:
                    proc = psutil.Process(pid)
                    read = getattr(proc, "net_connections", None) or proc.connections
                    found += [(pid, c) for c in read(kind="tcp")]
                except (psutil.Error, OSError):
                    continue
        ports = {}
        for pid, c in found:
            port = getattr(c.laddr, "port", 0)
            if not port:
                continue
            if c.status == psutil.CONN_LISTEN and pid in owner:
                ports.setdefault(owner[pid].key, set()).add(port)
            elif c.status == psutil.CONN_ESTABLISHED:
                self.busy.add(port)
        for u in dev.units.values():
            u.ports = sorted(ports.get(u.key, ()))

    def scan(self):
        self._load()
        above, p = set(), self.procs.get(os.getpid())
        while p and p.ppid in self.procs and p.ppid not in above:
            above.add(p.ppid)
            p = self.procs[p.ppid]
        self.above = above
        order, seen = [], set()
        stack = [p for p in self.procs.values() if p.ppid not in self.procs]
        while stack:
            p = stack.pop()
            if p.pid in seen:
                continue
            seen.add(p.pid)
            order.append(p)
            stack.extend(p.kids)
        groups = {}
        for p in order:
            self._place(p)
            g = groups.setdefault(p.group, Group(p.group))
            u = g.units.setdefault(p.unit, Unit("u:" + p.unit, p.unit, p.group))
            g.procs.append(p)
            u.procs.append(p)
        for g in groups.values():
            g.protected = next((p.protected for p in g.procs if p.protected), "")
            if not g.protected and g.name not in (DEV, AGENTS) and any(p.pid in above for p in g.procs):
                g.protected = HOSTS_ME
            for u in g.units.values():
                u.protected = g.protected or (HOSTS_ME if any(p.pid in above for p in u.procs) else "")
                if g.name == AGENTS:
                    u.name = self._agent_name(u)
                elif g.name == DEV:
                    u.name = u.name[4:]
        self._read_ports(groups.get(DEV))
        self.groups = sorted(groups.values(), key=lambda g: -g.total)
        return self.groups


def still_running(ident) -> bool:
    pid, start = ident
    try:
        proc = psutil.Process(pid)
        return abs(proc.create_time() - start) < SAME_START and proc.status() not in GONE
    except psutil.NoSuchProcess:
        return False
    except (psutil.Error, OSError):
        return True


def signal_process(ident, force: bool) -> bool:
    pid, start = ident
    proc = psutil.Process(pid)
    if abs(proc.create_time() - start) >= SAME_START:
        return False
    if force:
        proc.kill()
    elif OS == "windows":
        return subprocess.run(["taskkill", "/PID", str(pid)], capture_output=True, timeout=15).returncode == 0
    else:
        proc.terminate()
    return True


def stop(idents, force: bool = False) -> list:
    scanner = Scanner()
    scanner.scan()
    done = []
    for pid, start in idents:
        p = scanner.procs.get(pid)
        if p is None or abs(p.start - start) >= SAME_START or p.protected or not p.mine or pid == os.getpid() or pid in scanner.above:
            continue
        try:
            if signal_process((pid, start), force):
                done.append((pid, start))
        except (psutil.Error, OSError, subprocess.SubprocessError):
            continue
    return done


def quit_targets(procs: list) -> list:
    if all(p.group == DEV for p in procs):
        return list(procs)
    ids = {p.pid for p in procs}
    return [p for p in procs if p.ppid not in ids]


def size(b: float) -> str:
    return f"{b / 1024 ** 3:.1f} GB" if b >= 1000 * MB else f"{b / MB:.0f} MB"


def span(s: float) -> str:
    s = int(s)
    if s < 90:
        return f"{s} seconds"
    if s < 5400:
        return f"{s // 60} minutes"
    if s < 172800:
        return f"{s / 3600:.1f} hours"
    return f"{s // 86400} days"


def dev_worker_of(pid: int) -> str:
    try:
        env = psutil.Process(pid).environ()
    except (psutil.Error, OSError):
        return ""
    agent_id = env.get("AGENT_ID", "")
    same_platform = PLATFORM_URL and env.get("DISPATCHKIT_REMOTE_URL", "").rstrip("/") == PLATFORM_URL
    return agent_id if env.get("DEV_SESSION") and same_platform and agent_id != OWN_ID else ""


def platform(method: str, path: str, body=None, timeout: int = 20):
    req = urllib.request.Request(
        PLATFORM_URL + path,
        data=json.dumps(body).encode() if body is not None else None,
        method=method,
        headers={"Authorization": f"Bearer {PLATFORM_TOKEN}", "Content-Type": "application/json", "User-Agent": "dispatcher-system-monitor"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            return json.loads(res.read() or b"{}")
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")[:300]
        try:
            detail = json.loads(detail).get("detail") or json.loads(detail).get("error") or detail
        except (ValueError, AttributeError):
            pass
        raise RuntimeError(f"Dispatcher answered {e.code}: {detail}") from None


def send_down(agent_id: str):
    platform("POST", f"/api/v2/agents/{agent_id}/command", {"text": "down", "meta": {"via": "system-monitor"}}, timeout=15)


def read_units() -> dict:
    if not shutil.which("systemctl"):
        return {}
    try:
        out = subprocess.run(
            ["systemctl", "--user", "list-units", "--all", "--plain", "--no-legend", "dispatcher-remote@*"],
            capture_output=True, text=True, timeout=10,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return {}
    units = {}
    for line in out.splitlines():
        cols = line.split()
        if len(cols) >= 4 and cols[0].startswith("dispatcher-remote@") and cols[1] == "loaded":
            units[cols[0][len("dispatcher-remote@"):-len(".service")]] = {"active": cols[2], "sub": cols[3]}
    return units


def parse_time(text):
    try:
        when = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


def every(minutes: int) -> str:
    if minutes % 1440 == 0:
        return "every day" if minutes == 1440 else f"every {minutes // 1440} days"
    if minutes % 60 == 0:
        return "every hour" if minutes == 60 else f"every {minutes // 60} hours"
    return f"every {minutes} minutes"


def last_line(text: str) -> str:
    lines = [line.strip() for line in str(text or "").splitlines() if line.strip()]
    return lines[-1][:200] if lines else ""


def worker_row(agent: dict, status: dict, schedule: dict, unit, host: str, now: datetime) -> dict:
    mode = schedule.get("mode") or ""
    local = status.get("local") or None
    setup = status.get("needs_setup") or None
    alerts = status.get("alerts") or {}
    tone, state, note, since, actions = "off", "Off", "", "", []
    if agent["id"] == OWN_ID:
        tone, state, note = "ok", "This worker", f"on {host}"
    elif mode == "local" or local:
        beat = parse_time((local or {}).get("heartbeat"))
        since = (local or {}).get("heartbeat") or ""
        where = (local or {}).get("host") or "your computer"
        if unit:
            actions = ["restart", "stop"] if unit["active"] in ("active", "activating") else ["start"]
        if setup or (local or {}).get("state") == "needs_setup":
            tone, state = "warn", "Needs setup"
            note = (setup or {}).get("hint") or "Missing: " + ", ".join((setup or {}).get("missing") or ["a setting"])
        elif local and local.get("alive"):
            tone, state, note, since = "ok", "Working" if local.get("state") == "working" else "Running", f"on {where}", ""
        elif unit and (unit["sub"] in ("auto-restart", "failed") or unit["active"] == "failed"):
            tone, state, note = "bad", "Keeps crashing", f"Its service on {host} exits and is started again. Logs: journalctl --user -u {UNIT.format(agent['id'])}"
        elif unit and unit["active"] == "active":
            tone, state, note = "bad", "Not reporting", f"Its service is running on {host} but Dispatcher has not heard from it"
        elif local and local.get("state") == "stopped":
            note = f"Stopped on {where}"
        elif beat and (now - beat).total_seconds() < QUIET_HOURS * 3600:
            tone, state, note = "warn", "Went quiet", f"Stopped reporting from {where} without a clean stop"
        elif local:
            note = f"Last ran on {where}"
        else:
            note, since = "Runs on your own computer; not started yet", ""
    else:
        kind = status.get("status") or ""
        running = kind == "running"
        actions = ["stop"] if running else ["start"]
        crash = status.get("boot_error") or status.get("crash_excerpt")
        started = parse_time(schedule.get("last_started_at"))
        minutes = int(schedule.get("every_minutes") or 0)
        since = schedule.get("last_started_at") or ""
        if setup:
            tone, state, actions = "warn", "Needs setup", []
            note = setup.get("hint") or "Missing: " + ", ".join(setup.get("missing") or ["a setting"])
        elif crash or (kind == "exited" and status.get("exit_code") not in (None, 0, 137)):
            tone, state, note = "bad", "Crashed", last_line(crash) or f"Exited with code {status.get('exit_code')}"
        elif running:
            tone, state, since = "ok", "Running", status.get("started_at") or ""
        elif mode == "always_on":
            tone, state, note = "bad", "Stopped", "Set to always on, but it is not running"
        elif mode == "interval" and (schedule.get("paused_reason") or schedule.get("enabled") is False):
            tone, state, note = "warn", "Paused", str(schedule.get("paused_reason") or "Its schedule is switched off")
        elif mode == "interval" and minutes and started and (now - started).total_seconds() > minutes * 120 + 1800:
            tone, state, note = "bad", "Missed its run", f"Runs {every(minutes)}"
        elif mode == "interval" and minutes:
            tone, state, note = "ok", "Scheduled", f"Runs {every(minutes)}"
        else:
            state = "On demand"
    own = agent["id"] == OWN_ID
    errors, infos = (0 if own else int(alerts.get("error") or 0)), (0 if own else int(alerts.get("info") or 0))
    latest = (alerts.get("latest") or [{}])[0].get("title") or ""
    if errors:
        if tone in ("ok", "off"):
            tone, state = "bad", "Reported a problem"
        note = f"{plural(errors, 'unread error')}: {latest}"[:240]
    elif infos and tone in ("ok", "off"):
        note = f"{plural(infos, 'unread update')}: {latest}"[:240]
    return {"id": agent["id"], "name": agent.get("name") or agent["id"][:8], "tone": tone, "state": state, "note": note[:240], "since": since, "actions": actions}


def plural(count: int, word: str) -> str:
    return f"{count} {word}" if count == 1 else f"{count} {word}s"


class SystemMonitor(Agent):
    async def setup(self):
        self.load_state()
        self.view = None
        self.asked = {}
        self.owners = {}
        self.claude_at = {}
        self.sent = None
        self.sent_at = 0.0
        self.workers = None
        self.units = {}
        self.bases = {}
        self.bases_at = -1e9
        self.swept_at = -1e9
        self.workers_sent = None
        self.workers_sent_at = 0.0
        self.totals = TotalsReader()
        self.scanner = Scanner()
        self.scanner.scan()
        self.clear_needs_setup()
        logger.info("watching %s (%s)", socket.gethostname(), OS)

    def find(self, key: str):
        for group in self.scanner.groups:
            if group.name in (DEV, AGENTS):
                if key in group.units:
                    return group.units[key]
            elif group.name == key and group.name != ME:
                return group
        return None

    def label(self, key: str, unit) -> str:
        return f"Claude Code · {unit.name}" if unit.group == AGENTS else unit.name

    def stuck(self, key: str) -> bool:
        ask = self.asked.get(key)
        if not ask:
            return False
        ask["ids"] = [i for i in ask["ids"] if still_running(i)]
        waited = time.monotonic() - ask["at"]
        if not ask["ids"] or waited > 600:
            del self.asked[key]
            return False
        return waited >= GRACE_SECONDS

    def owner(self, unit) -> str:
        root = unit.procs[0]
        if root.id not in self.owners:
            self.owners[root.id] = dev_worker_of(root.pid)
        return self.owners[root.id]

    def note_claude(self, now: float):
        busy = {}
        for p in self.scanner.procs.values():
            if p.group == AGENTS:
                where = folder_label(p.cwd)
                busy[where] = busy.get(where, 0.0) + p.cpu * NCPU
        for where, percent in busy.items():
            if percent >= CLAUDE_BUSY_CORE_PERCENT:
                self.claude_at[where] = now
        self.claude_at = {k: t for k, t in self.claude_at.items() if now - t < CLAUDE_RECENT_SECONDS}

    def row(self, key: str, unit) -> dict:
        return {
            "key": key, "name": self.label(key, unit), "bytes": unit.total, "cpu": round(unit.cpu),
            "count": len(unit.procs), "locked": unit.protected, "stuck": self.stuck(key),
        }

    def dev_row(self, key: str, unit, connected: set) -> dict:
        age = max(self.scanner.age(p) for p in unit.procs)
        in_use = sorted(connected.intersection(unit.ports))
        on = f" on port {unit.ports[0]}" if unit.ports else ""
        if age < SETTLE_SECONDS:
            state, why = "starting", f"Started {span(age)} ago"
        elif in_use:
            state, why = "open", f"Something is connected on port {in_use[0]}"
        elif unit.name in self.claude_at:
            state, why = "claude", "Claude worked in this folder in the last 15 minutes"
        else:
            state, why = "idle", f"Nothing is connected{on}"
        return {**self.row(key, unit), "state": state, "why": why, "owner": self.owner(unit)}

    def read(self) -> dict:
        t = self.totals.read()
        groups = self.scanner.scan()
        self.note_claude(time.monotonic())
        connected = self.scanner.busy
        dev, users = [], []
        for group in groups:
            if group.name == ME:
                continue
            if group.name == DEV:
                dev = [self.dev_row(key, unit, connected) for key, unit in group.units.items()]
            elif group.name == AGENTS:
                users += [self.row(key, unit) for key, unit in group.units.items()]
            else:
                users.append(self.row(group.name, group))
        live = {p.id for p in self.scanner.procs.values()}
        self.owners = {i: owner for i, owner in self.owners.items() if i in live}
        dev.sort(key=lambda r: -r["bytes"])
        users.sort(key=lambda r: -r["bytes"])
        idle = [r for r in dev if r["state"] == "idle"]
        swap = t.swap if SWAP_FIXED else 0.0
        early = MEMORY_ALERT if SWAP_FIXED else MEMORY_URGENT
        if t.stall >= STALL_URGENT or t.pressure == "critical" or (SWAP_FIXED and t.mem >= MEMORY_URGENT) or swap >= SWAP_URGENT:
            level = "urgent"
        elif t.mem >= early or swap >= SWAP_ALERT or t.pressure:
            level = "early"
        else:
            level = "ok"
        return {
            "at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "host": socket.gethostname(),
            "system": OS,
            "level": level,
            "calm": t.mem < early - CALM_MARGIN and swap < SWAP_ALERT - CALM_MARGIN and not t.pressure,
            "memory": {"used": t.mem_used, "total": t.mem_total, "percent": round(t.mem, 1), "early": early, "urgent": MEMORY_URGENT if SWAP_FIXED else 101},
            "swap": {"used": t.swap_used, "total": t.swap_total, "percent": round(t.swap, 1), "early": SWAP_ALERT, "urgent": SWAP_URGENT, "fixed": SWAP_FIXED},
            "cpu": round(t.cpu),
            "stall": round(t.stall, 1),
            "pressure": t.pressure,
            "dev": dev,
            "dev_bytes": sum(r["bytes"] for r in dev),
            "idle": {"count": len(idle), "bytes": sum(r["bytes"] for r in idle)},
            "users": users[:USER_ROWS],
        }

    def line(self, view: dict) -> str:
        return f"Memory {view['memory']['percent']:.0f}% · swap {view['swap']['percent']:.0f}% · processor {view['cpu']}%"

    def advice(self, view: dict) -> str:
        idle, dev = view["idle"], view["dev"]
        if idle["count"]:
            return f"{plural(idle['count'], 'idle dev server')} hold {size(idle['bytes'])}. Open this worker and press Close idle to get it back."
        biggest = ", ".join(f"{r['name']} {size(r['bytes'])}" for r in view["users"][:3])
        servers = f"{plural(len(dev), 'dev server')} in use hold {size(view['dev_bytes'])}. " if dev else ""
        return f"{servers}Biggest programs: {biggest}."

    def judge(self, view: dict):
        rank = LEVELS.index(view["level"])
        last = LEVELS.index(self.state.get("alert_level", "ok"))
        now = time.time()
        if rank == 0:
            if last and view["calm"]:
                self.state["alert_level"] = "ok"
                self.save_state()
            return
        if rank <= last and now - self.state.get("alert_at", 0) < REPEAT_SECONDS:
            return
        self.state.update({"alert_level": view["level"], "alert_at": now})
        self.save_state()
        urgent = view["level"] == "urgent"
        by_memory = view["memory"]["percent"] >= view["memory"]["urgent" if urgent else "early"]
        what = "Memory" if by_memory or view["stall"] >= STALL_URGENT or view["pressure"] else "Swap"
        head = f"{what} is nearly full" if urgent else f"{what} is filling up"
        stall = f" Programs spent {view['stall']:.0f}% of the last 10 seconds waiting for memory, which is how a freeze starts." if view["stall"] >= STALL_URGENT else ""
        if view["pressure"]:
            stall = " macOS reports that memory is under pressure."
        text = f"{self.line(view)}.{stall} {self.advice(view)} Nothing has been stopped."
        self.alert(
            f"{head}: memory {view['memory']['percent']:.0f}%, swap {view['swap']['percent']:.0f}%",
            {"text": text, "level": view["level"], "memory": view["memory"]["percent"], "swap": view["swap"]["percent"], "idle": view["idle"]},
            level="error" if urgent else "info",
            kind="warning",
        )

    def signature(self, view: dict):
        return (
            view["level"], round(view["memory"]["percent"]), round(view["swap"]["percent"]), round(view["cpu"] / 15),
            tuple((r["key"], r["state"], r["stuck"], r["bytes"] >> 28) for r in view["dev"]),
            tuple((r["key"], r["stuck"], r["bytes"] >> 28) for r in view["users"]),
        )

    def refresh(self, force: bool = False):
        view = self.read()
        self.view = view
        self.judge(view)
        key, now = self.signature(view), time.monotonic()
        if force or key != self.sent or now - self.sent_at >= HEARTBEAT_SECONDS:
            self.sent, self.sent_at = key, now
            self.record("snapshot", view, title=self.line(view))

    def sweep(self) -> dict:
        agents = platform("GET", "/api/v2/agents/?mine=1")
        agents = agents if isinstance(agents, list) else agents.get("agents", [])
        schedules = platform("GET", "/api/agents/schedules").get("schedules") or {}
        seen = platform("GET", "/api/alerts/seen").get("seen") or {}
        statuses = platform("POST", "/api/v2/agents/status", {"ids": [a["id"] for a in agents], "alerts_since": seen}, timeout=45).get("statuses") or {}
        if time.monotonic() - self.bases_at > BASES_SECONDS:
            self.bases = {b.get("id"): b.get("name") for b in platform("GET", "/api/workspace").get("bases") or []}
            self.bases_at = time.monotonic()
        self.units = read_units()
        host, now = socket.gethostname(), datetime.now(timezone.utc)
        rows = []
        for agent in agents:
            if agent["id"] not in statuses:
                continue
            row = worker_row(agent, statuses[agent["id"]], schedules.get(agent["id"]) or {}, self.units.get(agent["id"]), host, now)
            row["base"] = self.bases.get(agent.get("base_id")) or ""
            rows.append(row)
        rows.sort(key=lambda r: (TONES.index(r["tone"]), r["base"].lower(), r["name"].lower()))
        return {
            "at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "total": len(rows),
            "attention": sum(1 for r in rows if r["tone"] in ("bad", "warn")),
            "fine": sum(1 for r in rows if r["tone"] == "ok"),
            "rows": rows,
        }

    def judge_workers(self, view: dict):
        known = self.state.get("worker_problems") or {}
        broken = {r["id"]: r["state"] for r in view["rows"] if r["tone"] == "bad" and r["state"] != "Reported a problem"}
        fresh = [r for r in view["rows"] if r["id"] in broken and known.get(r["id"]) != broken[r["id"]]]
        if broken != known:
            self.state["worker_problems"] = broken
            self.save_state()
        if len(fresh) > SUMMARY_OVER:
            names = ", ".join(r["name"] for r in fresh[:6]) + ("…" if len(fresh) > 6 else "")
            self.alert(f"{len(fresh)} workers are not working as they should", {"text": f"{names}. Open this worker for what is wrong with each.", "workers": [{"id": r["id"], "name": r["name"], "state": r["state"]} for r in fresh]}, level="error", kind="worker")
            return
        for r in fresh:
            self.alert(f"{r['name']}: {r['state'].lower()}", {"text": r["note"], "worker": r["id"], "state": r["state"]}, level="error", kind="worker")

    async def watch_workers(self, force: bool = False):
        if not (PLATFORM_URL and PLATFORM_TOKEN):
            return
        now = time.monotonic()
        if not force and now - self.swept_at < SWEEP_SECONDS:
            return
        self.swept_at = now
        try:
            view = await asyncio.to_thread(self.sweep)
        except Exception as e:
            logger.warning("could not read the workers: %s", e)
            return
        self.workers = view
        self.judge_workers(view)
        key = json.dumps(view["rows"], sort_keys=True)
        if force or key != self.workers_sent or now - self.workers_sent_at >= WORKERS_HEARTBEAT_SECONDS:
            self.workers_sent, self.workers_sent_at = key, now
            self.record("workers", view, title=f"{plural(view['total'], 'worker')} · {view['attention']} need attention")

    async def control(self, verb: str, agent_id: str) -> str:
        row = next((r for r in (self.workers or {}).get("rows", []) if r["id"] == agent_id), None)
        if row is None or not UUID.match(agent_id):
            return "No such worker on this account."
        if verb not in row["actions"]:
            return f"`{verb}` is not available for {row['name']} right now."
        name = row["name"]
        try:
            if agent_id in self.units:
                done = await asyncio.to_thread(subprocess.run, ["systemctl", "--user", verb, UNIT.format(agent_id)], capture_output=True, text=True, timeout=45)
                if done.returncode != 0:
                    return f"Could not {verb} {name}: {last_line(done.stderr) or 'systemctl failed'}"
                reply = {"restart": f"Restarted {name} on this computer.", "start": f"Started {name} on this computer.", "stop": f"Stopped {name} on this computer. Its service starts it again at the next login if it is enabled."}[verb]
            else:
                await asyncio.to_thread(platform, "POST", f"/api/v2/agents/{agent_id}/{verb}", {}, 60)
                reply = f"Started {name}." if verb == "start" else f"Stopped {name}."
        except Exception as e:
            return f"Could not {verb} {name}: {e}"
        await asyncio.sleep(4)
        await self.watch_workers(force=True)
        return reply

    async def observe(self):
        self.refresh()
        await self.watch_workers()
        return None

    async def think(self, observation):
        return None

    async def close(self, keys: list) -> str:
        self.scanner.scan()
        units = {key: self.find(key) for key in keys}
        units = {key: unit for key, unit in units.items() if unit is not None and unit.group == DEV}
        if not units:
            return "Nothing to close: no such dev server is running now."
        freed = sum(unit.total for unit in units.values())
        ids = {key: [p.id for p in unit.procs] for key, unit in units.items()}
        names = {key: unit.name for key, unit in units.items()}

        def alive(key):
            return [i for i in ids[key] if still_running(i)]

        async def ask_worker(key, agent_id):
            try:
                await asyncio.to_thread(send_down, agent_id)
                return key
            except Exception as e:
                logger.warning("could not send down to %s for %s: %s", agent_id, names[key], e)
                return None

        owned = {key: self.owner(unit) for key, unit in units.items() if self.owner(unit)}
        asked = [key for key in await asyncio.gather(*(ask_worker(k, a) for k, a in owned.items())) if key]
        deadline = time.monotonic() + DOWN_WAIT_SECONDS
        while asked and time.monotonic() < deadline and any(alive(key) for key in asked):
            await asyncio.sleep(1)
        direct = [key for key in units if alive(key)]
        if direct:
            stop([i for key in direct for i in alive(key)], force=OS == "windows")
            for _ in range(GRACE_SECONDS):
                if not any(alive(key) for key in direct):
                    break
                await asyncio.sleep(1)
        left = [key for key in units if alive(key)]
        for key in left:
            self.asked[key] = {"at": time.monotonic() - GRACE_SECONDS, "ids": alive(key)}
        closed = len(units) - len(left)
        parts = []
        if closed:
            only = names[next(key for key in units if key not in left)] if closed == 1 else ""
            parts.append(f"Closed {only or plural(closed, 'dev server')}, about {size(freed)} given back." if not left else f"Closed {plural(closed, 'dev server')}.")
        offline = [key for key in direct if key in asked and key not in left]
        if offline:
            parts.append(f"{plural(len(offline), 'Claude Dev worker')} did not answer, so {'its server was' if len(offline) == 1 else 'their servers were'} stopped directly; the stop stays queued, so the app is not started again when the worker comes back.")
        if left:
            parts.append(f"Still running: {', '.join(names[key] for key in left)}. Press Force close on {'it' if len(left) == 1 else 'them'}.")
        return " ".join(parts)

    def quit(self, key: str, force: bool = False) -> str:
        if force:
            ask = self.asked.pop(key, None)
            left = [i for i in (ask or {}).get("ids", []) if still_running(i)]
            if not left:
                return "Nothing is left to force quit."
            done = stop(left, force=True)
            return f"Force quit {plural(len(done), 'process')}." if done else "Could not force quit it."
        self.scanner.scan()
        unit = self.find(key)
        if unit is None:
            return f"{key} is not running now."
        name = self.label(key, unit)
        if unit.protected:
            return f"{name} is not stopped from here: {unit.protected}."
        sent = stop([p.id for p in quit_targets(unit.procs)])
        if not sent and OS == "windows":
            self.asked[key] = {"at": time.monotonic() - GRACE_SECONDS, "ids": [p.id for p in unit.procs]}
            return f"{name} did not take the request to quit. Press Force quit to end it."
        if not sent:
            return f"Could not ask {name} to quit."
        self.asked[key] = {"at": time.monotonic(), "ids": [p.id for p in unit.procs]}
        return f"Asked {name} to quit. Force quit appears here if it is still running in a few seconds."

    async def on_command(self, command):
        text = command.get("text", "").strip()
        word, _, rest = text.partition(" ")
        word, rest = word.lower(), rest.strip()
        if word == "status":
            view = self.view or self.read()
            return f"{self.line(view)}. {self.advice(view)}"
        if word == "worker":
            verb, _, agent_id = rest.partition(" ")
            if verb.lower() in ("start", "stop", "restart") and agent_id.strip():
                return await self.control(verb.lower(), agent_id.strip())
            return "Use `worker start|stop|restart <worker id>`."
        if word == "workers":
            if not self.workers:
                return "The workers have not been read yet."
            wrong = [r for r in self.workers["rows"] if r["tone"] in ("bad", "warn")]
            return f"{plural(self.workers['total'], 'worker')}, {len(wrong)} need attention" + (": " + "; ".join(f"{r['name']} ({r['state'].lower()})" for r in wrong[:12]) if wrong else "") + "."
        if word == "close" and rest:
            if rest.lower() == "idle":
                keys = [r["key"] for r in (self.view or self.read())["dev"] if r["state"] == "idle"]
                if not keys:
                    return "No dev server is idle right now."
            else:
                keys = [rest]
            reply = await self.close(keys)
        elif word in ("quit", "force") and rest:
            unit = self.find(rest)
            if word == "quit" and unit is not None and unit.group == DEV:
                reply = await self.close([rest])
            else:
                reply = self.quit(rest, force=word == "force")
        else:
            return "Commands: `status`, `workers`, `worker start|stop|restart <id>`, `close idle`, `close <dev server>`, `quit <program>`, `force <program>`."
        self.refresh(force=True)
        return reply


def check():
    totals, scanner = TotalsReader(), Scanner()
    scanner.scan()
    time.sleep(1)
    began = time.monotonic()
    groups = scanner.scan()
    took = time.monotonic() - began
    t = totals.read()
    assert t.mem_total > MB and 0 < t.mem <= 100, "memory was not read"
    assert scanner.procs[os.getpid()].group == ME, "this process was not found"
    assert sum(g.total for g in groups) > 0, "no process memory was read"
    assert sum(1 for p in scanner.procs.values() if p.mine) > 0, "no process of this user was found"
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    try:
        time.sleep(1)
        ident = (child.pid, psutil.Process(child.pid).create_time())
        assert still_running(ident), "the test process was not seen"
        assert stop([ident]) == [], "a process of the monitor itself was not refused"
        soft(lambda: signal_process(ident, False), False)
        try:
            child.wait(5)
        except subprocess.TimeoutExpired:
            signal_process(ident, True)
            child.wait(10)
        assert not still_running(ident), "the test process was not stopped"
    finally:
        if child.poll() is None:
            child.kill()
    print(json.dumps({
        "system": OS, "processes": len(scanner.procs), "scan_seconds": round(took, 3),
        "memory_percent": round(t.mem, 1), "swap_percent": round(t.swap, 1), "processor_percent": round(t.cpu),
        "biggest": [{"name": g.name, "size": size(g.total), "locked": bool(g.protected)} for g in groups[:8]],
    }, indent=2))


if __name__ == "__main__":
    if "--check" in sys.argv:
        check()
    else:
        asyncio.run(SystemMonitor().run())
