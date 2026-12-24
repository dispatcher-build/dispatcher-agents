"""
Claude Dev: a Claude Code session with its own worktree, branch, port and window.

One worker is one worktree of DEV_REPO: its own branch, its own pair of app ports, that
branch's app kept running and shown in the worker's page, and a Claude Code conversation
working in that worktree on this machine's Claude Code login. Start as many as there are
tasks. The `dev_*` tools on the dispatcher MCP server create and drive them too.

  dispatcher run --remote <agent-id>     # what the desktop app runs for every local worker

Commands: up | down | sync | pr | close | open <path> | shot [path] | stop | status.
Anything else is a task for this worker's Claude. The app starts by itself.
"""

import asyncio
import fcntl
import json
import logging
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import urllib.error
import threading
import urllib.request
from datetime import datetime, timezone
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "lib"))

from dispatchkit import Agent, phase

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

LEAD = os.environ.get("DEV_ROLE", "").strip().lower() == "lead"
REPO = os.environ.get("DEV_REPO", "").strip()
BASE_BRANCH = os.environ.get("DEV_BASE_BRANCH", "main").strip() or "main"
SETUP_COMMAND = os.environ.get("DEV_SETUP_COMMAND", "").strip()
UP_COMMAND = os.environ.get("DEV_UP_COMMAND", "").strip()
DOWN_COMMAND = os.environ.get("DEV_DOWN_COMMAND", "").strip()
SEED_COMMAND = os.environ.get("DEV_SEED_COMMAND", "").strip()
PERMISSION_MODE = os.environ.get("DEV_PERMISSION_MODE", "acceptEdits").strip() or "acceptEdits"
MODEL = os.environ.get("DEV_MODEL", "").strip() or None
BRIEF = os.environ.get("DEV_BRIEF", "").strip()
WORDS = ("up", "down", "sync", "pr", "close", "stop")
EDIT_TOOLS = ["Read", "Edit", "Write", "MultiEdit", "Glob", "Grep", "Bash", "WebFetch", "WebSearch", "TodoWrite"]
AUTH_HINT = "Claude Code is not signed in on this machine. Run `claude` in a terminal, log in, then ask again."
DIRECTIVE = re.compile(r"^(OPEN (/\S*)|SHOT (/\S*)|PR)$")
NO_BROWSER = "No Chrome or Chromium was found on this computer to take the screenshot. Install one, or set DEV_BROWSER to its path."
SESSION_PROMPT = (
    "You are a Claude Code session working in your own git worktree of this repository, on branch "
    "{branch} (base {base}). Other sessions work in other worktrees at the same time, so stay in this "
    "one. Finish each task completely: edit, run the relevant checks, and commit with a clear message. "
    "Reply in a few short lines: what changed and anything the user must decide.\n\n"
    "This worktree's copy of the app runs on PORT={port} and API_PORT={api_port} (also FRONTEND_PORT "
    "and BACKEND_PORT, set in your environment), and Dispatcher keeps it running and shows it to the "
    "user in a window next to this conversation. Use http://localhost:{port} for anything you run or "
    "test, never the default ports. DEV_SESSION holds this session's name; use it to name anything "
    "that must not be shared with other sessions, such as a database.\n\n"
    "Dispatcher acts on these lines when they are the last lines of your reply, each alone on a line:\n"
    "OPEN /path   shows that page of the app in the user's window. Use it when asked for a demo, and "
    "after a change the user should look at.\n"
    "SHOT /path   takes a screenshot of that page of the running app and gives it to the user. One "
    "line per screenshot.\n"
    "PR           rebases on {base}, pushes the branch and opens or updates the pull request. Use it "
    "only when the user asks for a pull request, after committing. Never push or open one yourself."
)
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,60}$")
APP_PATH = re.compile(r"^/(?!/)[^\s\\]{0,500}$")
SLOTS_FILE = Path.home() / ".dispatchkit" / "dev-slots.json"
APP_START_SECONDS = 240
PR_CHECK_TICKS = 3
MAX_MESSAGE_BYTES = 64 * 1024 * 1024
SETUP_TIMEOUT_SECONDS = 1800
ENV_TEMPLATE_SUFFIXES = (".example", ".sample", ".template", ".dist")
NO_COMMAND = (
    "Could not tell how to start this project's app: no `dev.sh`, no `dev` or `start` script in "
    "`package.json`, no `manage.py`, no `dev` target in a `Makefile` and no `index.html`. "
    "Set DEV_UP_COMMAND in this worker's settings and restart it."
)


def adopt_shell_path():
    shell = os.environ.get("SHELL") or "/bin/bash"
    try:
        out = subprocess.run([shell, "-ilc", 'printf "__PATH__%s__PATH__" "$PATH"'], capture_output=True, text=True, timeout=15, stdin=subprocess.DEVNULL).stdout
    except (OSError, subprocess.SubprocessError):
        return
    found = re.search(r"__PATH__(.*?)__PATH__", out, re.S)
    if not found:
        return
    current = [d for d in os.environ.get("PATH", "").split(os.pathsep) if d]
    extra = [d for d in found.group(1).split(os.pathsep) if d and d not in current]
    os.environ["PATH"] = os.pathsep.join(current + list(dict.fromkeys(extra)))


def run_git(cwd, *args, timeout=120):
    proc = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True, timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout).strip() or f"git {' '.join(args)} failed")
    return proc.stdout.strip()


def run_cmd(cwd, args, timeout=120, env=None):
    proc = subprocess.run(args, cwd=str(cwd), capture_output=True, text=True, timeout=timeout, env=env)
    return proc.returncode, (proc.stdout or "").strip(), (proc.stderr or "").strip()


def slot_env(slot: int) -> dict:
    return {
        "PORT": str(3000 + 10 * slot),
        "API_PORT": str(8000 + 10 * slot),
        "FRONTEND_PORT": str(3000 + 10 * slot),
        "BACKEND_PORT": str(8000 + 10 * slot),
    }


def port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("0.0.0.0", port))
            return True
        except OSError:
            return False


def port_listening(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", port)) == 0


def _slots(update):
    SLOTS_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(SLOTS_FILE, "a+") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        f.seek(0)
        try:
            claims = json.loads(f.read() or "{}")
        except ValueError:
            claims = {}
        claims = {k: v for k, v in claims.items() if Path(k).exists()}
        result = update(claims)
        f.seek(0)
        f.truncate()
        f.write(json.dumps(claims, indent=2))
        return result


def claim_slot(key: str) -> int:
    def update(claims):
        if key not in claims:
            taken = set(claims.values())
            claims[key] = next(
                n for n in range(1, 200)
                if n not in taken and port_free(3000 + 10 * n) and port_free(8000 + 10 * n)
            )
        return claims[key]
    return _slots(update)


def release_slot(key: str):
    _slots(lambda claims: claims.pop(key, None))


def copy_env_files(repo: Path, dest: Path) -> list:
    code, out, _ = run_cmd(repo, ["git", "ls-files", "--others", "--ignored", "--exclude-standard", "--directory"])
    if code != 0:
        return []
    copied = []
    for rel in out.splitlines():
        name = Path(rel).name
        if rel.endswith("/") or not (name == ".env" or name.startswith(".env.")) or name.endswith(ENV_TEMPLATE_SUFFIXES):
            continue
        src, dst = repo / rel, dest / rel
        if dst.exists() or not src.is_file():
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        copied.append(rel)
    return copied


def detect_app(root: Path) -> dict:
    if (root / "dev.sh").is_file():
        return {"setup": "", "up": "bash dev.sh"}
    try:
        scripts = json.loads((root / "package.json").read_text()).get("scripts") or {}
    except (OSError, ValueError, AttributeError):
        scripts = {}
    manager = next((name for lock, name in (("pnpm-lock.yaml", "pnpm"), ("yarn.lock", "yarn"), ("bun.lockb", "bun")) if (root / lock).is_file()), "npm")
    if scripts.get("dev"):
        return {"setup": f"{manager} install", "up": f"{manager} run dev {'-- ' if manager == 'npm' else ''}--port $PORT"}
    if scripts.get("start"):
        return {"setup": f"{manager} install", "up": f"{manager} run start"}
    if (root / "manage.py").is_file():
        return {"setup": "", "up": "python3 manage.py runserver $PORT"}
    try:
        if re.search(r"^dev:", (root / "Makefile").read_text(errors="replace"), re.M):
            return {"setup": "", "up": "make dev"}
    except OSError:
        pass
    if (root / "index.html").is_file():
        return {"setup": "", "up": "python3 -m http.server $PORT"}
    return {"setup": "", "up": ""}


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def tool_summary(inp: dict, cwd: str) -> str:
    for key in ("command", "file_path", "path", "pattern", "query", "url", "description", "name"):
        if inp.get(key):
            return str(inp[key]).replace(cwd + "/", "")[:160]
    return json.dumps(inp)[:160]


def find_browser() -> str:
    named = os.environ.get("DEV_BROWSER", "").strip()
    if named:
        return named
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "chrome"):
        found = shutil.which(name)
        if found:
            return found
    for pattern in ("chromium_headless_shell-*/*/chrome-headless-shell", "chromium-*/*/chrome"):
        found = sorted((Path.home() / ".cache" / "ms-playwright").glob(pattern))
        if found:
            return str(found[-1])
    mac = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
    return str(mac) if mac.exists() else ""


def serve_folder(folder: Path, port: int):
    try:
        server = ThreadingHTTPServer(("127.0.0.1", port), partial(SimpleHTTPRequestHandler, directory=str(folder)))
    except OSError:
        return None
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def log_tail(path: Path, lines: int = 15) -> str:
    try:
        return "\n".join(path.read_text(errors="replace").splitlines()[-lines:])
    except OSError:
        return ""


def group_alive(pid) -> bool:
    try:
        os.killpg(int(pid), 0)
        return True
    except (OSError, TypeError, ValueError):
        return False


def frame_refusal(url: str) -> str:
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"Accept": "text/html"}), timeout=20) as res:
            headers = res.headers
    except urllib.error.HTTPError as e:
        headers = e.headers
    except Exception:
        return ""
    option = (headers.get("X-Frame-Options") or "").strip()
    if option.lower() in ("deny", "sameorigin"):
        return f"X-Frame-Options: {option}"
    for policy in headers.get_all("Content-Security-Policy") or []:
        found = re.search(r"frame-ancestors([^;]*)", policy, re.I)
        if found and not re.search(r"(^|\s)\*(\s|$)|localhost|dispatcher\.build", found.group(1)):
            return f"Content-Security-Policy: frame-ancestors {found.group(1).strip()}"
    return ""


def repo_check():
    repo = Path(REPO).expanduser().resolve() if REPO else None
    if not repo or not repo.is_dir() or run_cmd(repo, ["git", "rev-parse", "--git-dir"])[0] != 0:
        return repo, ["DEV_REPO"], ["DEV_REPO must be the path of a git repository on this machine"]
    return repo, [], []


class Platform:
    def __init__(self):
        self.url = os.environ.get("DISPATCHKIT_REMOTE_URL", "").rstrip("/")
        self.token = os.environ.get("DISPATCHKIT_TOKEN", "")

    @property
    def ready(self) -> bool:
        return bool(self.url and self.token)

    def call(self, method: str, path: str, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(
            self.url + path, data=data, method=method,
            headers={"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as res:
                return json.loads(res.read() or b"{}")
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")[:300]
            raise PlatformError(e.code, detail) from None

    async def acall(self, method: str, path: str, body=None):
        return await asyncio.to_thread(self.call, method, path, body)


class PlatformError(RuntimeError):
    def __init__(self, status: int, detail: str):
        super().__init__(f"Dispatcher answered {status}: {detail}")
        self.status = status


class Session(Agent):
    async def setup(self):
        self.load_state()
        self.cwd = None
        self.starting = False
        self.proc = None
        self.background = set()
        self.client = None
        self.consumer = None
        self.queue = asyncio.Queue()
        self.busy = False
        self.doing = ""
        self.drawn = 0.0
        self.platform = Platform()
        if LEAD or "sessions" in self.state or "roster" in self.state:
            self.needs_setup("DEV_SESSION", "Claude Dev no longer uses a lead worker: every worker is one worktree. This worker can be deleted.")
            return
        self.name = os.environ.get("DEV_SESSION", "").strip() or "-".join(re.findall(r"[a-z0-9]+", (self.config.name or "").lower()))[:40]
        repo, missing, hints = repo_check()
        os.environ["DEV_SESSION"] = self.name
        if not NAME.match(self.name):
            missing.append("DEV_SESSION")
            hints.append("DEV_SESSION must be a branch-style name (letters, numbers, dashes, dots) for this worker's worktree and branch")
        if missing:
            self.needs_setup(missing, "; ".join(hints))
            return
        self.clear_needs_setup()
        self.repo = repo
        path = repo.parent / f"{repo.name}.worktrees" / self.name
        if not path.is_dir():
            path.parent.mkdir(parents=True, exist_ok=True)
            if run_cmd(repo, ["git", "rev-parse", "--verify", "--quiet", f"refs/heads/{self.name}"])[0] == 0:
                run_git(repo, "worktree", "add", str(path), self.name)
            else:
                run_git(repo, "worktree", "add", "--no-track", "-b", self.name, str(path), self._fresh_base())
        else:
            code, out, _ = run_cmd(path, ["git", "rev-parse", "--show-toplevel", "--git-common-dir"])
            found = out.splitlines()
            common = run_cmd(repo, ["git", "rev-parse", "--git-common-dir"])[1]
            if code != 0 or len(found) != 2 or not os.path.samefile(found[0], path) or not os.path.samefile(path / found[1], repo / common):
                self.needs_setup("worktree", f"The folder {path} already exists but is not a git worktree of {repo}. Move or delete that folder, then restart this session."[:500])
                return
        copy_env_files(repo, path)
        self.slot = claim_slot(str(path))
        self.cwd = path
        self.shots = self.config.data_dir / "shots"
        self.shots.mkdir(parents=True, exist_ok=True)
        self.shots_port = serve_folder(self.shots, self._port() + 5) and self._port() + 5
        if self.state.pop("pending", None):
            self.state["answer"] = "A restart interrupted the last request. Ask again if you still want it."
            self.save_state()
        self.consumer = asyncio.create_task(self._consume())
        self._publish(force=True)
        logger.info("session %s ready in %s, slot %s", self.name, path, self.slot)
        if not self.state.get("app_stopped") and self.state.get("app_state") != "running":
            self.starting = True
            self._spawn(self._up())

    def _spawn(self, coro):
        task = asyncio.create_task(coro)
        self.background.add(task)
        task.add_done_callback(self.background.discard)

    async def teardown(self):
        if self.consumer:
            self.consumer.cancel()
        await self._disconnect()

    async def _disconnect(self):
        if self.client is not None:
            try:
                await self.client.disconnect()
            except Exception as e:
                logger.warning("disconnect: %s", e)
            self.client = None

    def _options(self):
        from claude_agent_sdk import ClaudeAgentOptions

        env = slot_env(self.slot)
        branch = run_git(self.cwd, "rev-parse", "--abbrev-ref", "HEAD")
        append = SESSION_PROMPT.format(branch=branch, base=BASE_BRANCH, port=env["PORT"], api_port=env["API_PORT"])
        if BRIEF:
            append += "\n\n" + BRIEF
        return ClaudeAgentOptions(
            cwd=str(self.cwd), permission_mode=PERMISSION_MODE, resume=self.state.get("claude_id"), model=MODEL,
            allowed_tools=EDIT_TOOLS, env=env, setting_sources=["user", "project", "local"],
            max_buffer_size=MAX_MESSAGE_BYTES,
            system_prompt={"type": "preset", "preset": "claude_code", "append": append},
        )

    def _enqueue(self, text: str) -> str:
        waiting = self.busy or not self.queue.empty()
        self.state.setdefault("pending", []).append(text)
        self.save_state()
        self.queue.put_nowait(text)
        return "Queued; it starts when the current request finishes." if waiting else "Working on it."

    async def _consume(self):
        while not self._shutdown_event.is_set():
            text = await self.queue.get()
            try:
                await self._turn(text)
            except Exception as e:
                logger.exception("request failed")
                self.state["answer"] = f"That request failed and was not re-run: {e}"
            self.busy, self.doing = False, ""
            self.state["pending"] = (self.state.get("pending") or [])[1:]
            self.save_state()
            self._publish()

    async def _stop(self) -> str:
        while not self.queue.empty():
            self.queue.get_nowait()
        self.state["pending"] = (self.state.get("pending") or [])[:int(self.busy)]
        self.save_state()
        if self.busy and self.client is not None:
            await self.client.interrupt()
            return "Stopping."
        return "Nothing is running."

    async def _turn(self, text: str):
        from claude_agent_sdk import AssistantMessage, ClaudeSDKClient, ResultMessage, TextBlock, ToolUseBlock

        if not self._tracked_changes():
            ahead, behind = self._ahead_behind()
            if behind and not ahead:
                run_cmd(self.cwd, ["git", "merge", "--ff-only", BASE_BRANCH])
        started = now()
        self.busy, self.doing = True, "Starting"
        self.state.update({"asked": text[:300], "answer": ""})
        self._publish()
        steps, answer, error = 0, "", None
        try:
            if self.client is None:
                self.client = ClaudeSDKClient(options=self._options())
                await self.client.connect()
            await self.client.query(text)
            async for message in self.client.receive_response():
                if isinstance(message, AssistantMessage):
                    for block in message.content:
                        if isinstance(block, ToolUseBlock):
                            self.doing = f"{block.name}: {tool_summary(block.input, str(self.cwd))}"
                        elif isinstance(block, TextBlock) and block.text.strip():
                            self.doing = block.text.strip().splitlines()[0][:160]
                        else:
                            continue
                        steps += 1
                        if asyncio.get_running_loop().time() - self.drawn > 2:
                            self._publish()
                elif isinstance(message, ResultMessage):
                    self.state["claude_id"] = message.session_id
                    answer = message.result or answer
                    if message.is_error:
                        error = answer or message.subtype
        except Exception as e:
            logger.exception("turn failed")
            error = str(e)
            await self._disconnect()
        if error and re.search(r"log ?in|authenticat|401|api key", error, re.I):
            error = f"{error}\n\n{AUTH_HINT}"
        lines = (answer or "").rstrip().splitlines()
        asks = []
        while lines and (not lines[-1].strip() or DIRECTIVE.match(lines[-1].strip())):
            asks.insert(0, lines.pop().strip())
        answer = "\n".join(lines).rstrip()
        notes = []
        for ask in [] if error else asks:
            word, _, arg = ask.partition(" ")
            if word == "OPEN" and APP_PATH.match(arg):
                self.state["app_path"] = arg
            elif word == "SHOT":
                notes.append(await self._shot(arg))
            elif word == "PR":
                notes.append(self._pr())
        shown = "\n\n".join(part for part in (error or answer, "\n".join(notes)) if part)
        self.state["answer"] = shown[:4000] or "Done."
        self.save_state()
        self.record(
            "turn",
            {"session": self.name, "prompt": text, "steps": steps, "answer_md": shown, "error": error, "started": started, "finished": now()},
            title=f"{self.name}: {(shown or 'Done').strip().splitlines()[0][:90]}",
            alert="error" if error else None,
        )

    async def _shot(self, path: str) -> str:
        if not APP_PATH.match(path or "/"):
            return "Give a path inside this session's app, for example `shot /settings`."
        if not port_listening(self._port()):
            return "The app is not running, so there is nothing to take a screenshot of. Start it first."
        browser = await asyncio.to_thread(find_browser)
        if not browser:
            return NO_BROWSER
        name = f"{datetime.now().strftime('%m%d-%H%M%S')}-{'-'.join(re.findall(r'[A-Za-z0-9]+', path or '/'))[:40] or 'home'}.png"
        target = self.shots / name
        args = [browser, "--headless", "--no-sandbox", "--hide-scrollbars", "--window-size=1440,900", "--virtual-time-budget=8000", f"--screenshot={target}", f"http://localhost:{self._port()}{path or '/'}"]
        try:
            await asyncio.to_thread(subprocess.run, args, capture_output=True, timeout=90)
        except (OSError, subprocess.TimeoutExpired) as e:
            return f"The screenshot of {path} failed: {e}"
        if not target.is_file():
            return f"The screenshot of {path} failed: the browser wrote no image."
        return f"Screenshot of {path or '/'}: {target}"

    def _fresh_base(self) -> str:
        remote = f"origin/{BASE_BRANCH}"
        if run_cmd(self.repo, ["git", "fetch", "origin", BASE_BRANCH], timeout=300)[0] != 0:
            return BASE_BRANCH
        if run_cmd(self.repo, ["git", "merge-base", "--is-ancestor", remote, BASE_BRANCH])[0] == 0:
            return BASE_BRANCH
        return remote

    async def on_command(self, command: dict):
        text = (command.get("text") or "").strip()
        if self.cwd is None:
            return "This worker is waiting for configuration. Set DEV_REPO to the path of a git repository on this machine."
        word, _, rest = text.partition(" ")
        word, rest = word.lower(), rest.strip()
        if not text or word == "status":
            return self._line()
        if word == "open" and rest.startswith("/"):
            if not APP_PATH.match(rest):
                return "Give a path inside this session's app, for example `open /settings`."
            self.state["app_path"] = rest
            self.save_state()
            self._publish()
            return f"The app window opens at {rest}."
        if word == "shot" and (not rest or rest.startswith("/")):
            note = await self._shot(rest or self.state.get("app_path") or "/")
            self._publish()
            return note
        discard = word == "close" and rest.lower() == "discard"
        if (rest and not discard) or word not in WORDS:
            return self._enqueue(text)
        if word == "stop":
            return await self._stop()
        if word in ("sync", "pr", "close") and self.busy:
            return "Claude is still working here. Wait for it to finish, or stop it first."
        if self.starting:
            return "The app is still starting. Wait for it to finish, then try again."
        if word == "up":
            self.starting = True
            self._spawn(self._up())
            return f"Starting the app on port {self._port()}."
        if word == "down":
            return await self._down()
        if word == "sync":
            return self._sync()
        if word == "pr":
            return self._pr()
        return await self._close(discard)

    def _tracked_changes(self) -> bool:
        return bool(run_git(self.cwd, "status", "--porcelain", "--untracked-files=no"))

    def _ahead_behind(self):
        code, out, _ = run_cmd(self.cwd, ["git", "rev-list", "--left-right", "--count", f"{BASE_BRANCH}...HEAD"])
        if code != 0 or not out:
            return 0, 0
        behind, ahead = (int(x) for x in out.split())
        return ahead, behind

    def _sync(self) -> str:
        if self._tracked_changes():
            return "There are uncommitted changes. Commit them first, then sync again."
        ahead, behind = self._ahead_behind()
        if not behind:
            return f"Already up to date with `{BASE_BRANCH}`."
        if not ahead:
            run_git(self.cwd, "merge", "--ff-only", BASE_BRANCH)
            return f"Fast-forwarded to `{BASE_BRANCH}` ({behind} new commits)."
        code, out, err = run_cmd(self.cwd, ["git", "rebase", BASE_BRANCH], timeout=300)
        if code != 0:
            conflicts = run_git(self.cwd, "diff", "--name-only", "--diff-filter=U")
            run_cmd(self.cwd, ["git", "rebase", "--abort"])
            return f"Rebasing onto `{BASE_BRANCH}` conflicts, so nothing changed. Rebase in the worktree and resolve:\n{conflicts or (err or out)[:500]}"
        return f"Rebased {ahead} commit(s) onto `{BASE_BRANCH}` ({behind} new commits underneath)."

    def _pr(self) -> str:
        branch = run_git(self.cwd, "rev-parse", "--abbrev-ref", "HEAD")
        if self._tracked_changes():
            return "There are uncommitted changes. Commit them first, then open the PR again."
        if run_cmd(self.cwd, ["git", "fetch", "origin", BASE_BRANCH], timeout=300)[0] != 0:
            return f"Could not fetch `origin/{BASE_BRANCH}`. Check the repository has an `origin` remote you can reach."
        code, out, err = run_cmd(self.cwd, ["git", "rebase", f"origin/{BASE_BRANCH}"], timeout=300)
        if code != 0:
            conflicts = run_git(self.cwd, "diff", "--name-only", "--diff-filter=U")
            run_cmd(self.cwd, ["git", "rebase", "--abort"])
            return f"Rebasing onto `{BASE_BRANCH}` hit conflicts, so nothing was pushed. Rebase in the worktree and resolve:\n{conflicts or (err or out)[:500]}"
        if run_git(self.cwd, "rev-list", "--count", f"origin/{BASE_BRANCH}..HEAD") == "0":
            return f"`{branch}` has nothing that isn't already in `{BASE_BRANCH}`. Close this session when you're done with it."
        run_git(self.cwd, "push", "-u", "--force-with-lease", "--force-if-includes", "origin", branch, timeout=300)
        code, url, _ = run_cmd(self.cwd, ["gh", "pr", "list", "--head", branch, "--state", "open", "--json", "url", "--jq", ".[0].url // empty"])
        opened = False
        if code != 0 or not url:
            code, out, err = run_cmd(self.cwd, ["gh", "pr", "create", "--fill", "--base", BASE_BRANCH, "--head", branch], timeout=300)
            if code != 0:
                return f"Pushed `{branch}` but could not open the pull request: {err or out}"
            url, opened = out.splitlines()[-1].strip(), True
        self.state.update({"pr_url": url, "pr_state": "open"})
        self.save_state()
        self.record("pr", {"session": self.name, "url": url, "branch": branch, "text": f"Pull request: {url}"}, title=f"PR for {branch}", alert="info")
        self._publish()
        return f"{'Opened' if opened else 'Updated'} {url}"

    def _check_pr(self) -> bool:
        branch = run_git(self.cwd, "rev-parse", "--abbrev-ref", "HEAD")
        try:
            code, out, _ = run_cmd(self.cwd, ["gh", "pr", "list", "--head", branch, "--state", "all", "--limit", "1", "--json", "url,state", "--jq", '.[0] | "\\(.state) \\(.url)"'], timeout=60)
        except (OSError, subprocess.TimeoutExpired):
            return False
        state, _, url = out.strip().partition(" ")
        if code != 0 or not url.startswith("http"):
            return False
        found = {"pr_url": url, "pr_state": state.lower()}
        if all(self.state.get(k) == v for k, v in found.items()):
            return False
        self.state.update(found)
        self.save_state()
        return True

    def _merged(self, branch: str) -> bool:
        if self.state.get("pr_state") == "merged":
            return True
        run_cmd(self.repo, ["git", "fetch", "origin", BASE_BRANCH], timeout=300)
        return run_cmd(self.repo, ["git", "merge-base", "--is-ancestor", branch, f"origin/{BASE_BRANCH}"])[0] == 0

    async def _close(self, discard: bool = False) -> str:
        if not discard and run_git(self.cwd, "status", "--porcelain"):
            return "There are uncommitted changes or new files. Commit them first, or send `close discard` to throw them away."
        branch = run_git(self.cwd, "rev-parse", "--abbrev-ref", "HEAD")
        unmerged = self._ahead_behind()[0]
        await asyncio.to_thread(self._check_pr)
        merged = await asyncio.to_thread(self._merged, branch)
        await self._down()
        try:
            run_git(self.repo, "worktree", "remove", "--force", str(self.cwd))
        except RuntimeError as e:
            return f"Could not remove the worktree: {e}"
        release_slot(str(self.cwd))
        kept = f"Branch `{branch}` is kept with {unmerged} commit(s) not in `{BASE_BRANCH}`." if unmerged else f"Branch `{branch}` is kept."
        if merged and branch != BASE_BRANCH and run_cmd(self.repo, ["git", "branch", "-D", branch])[0] == 0:
            kept = f"Branch `{branch}` was merged, so the local branch is deleted too."
        self.record("session", {**self._view(closed=True)}, title=f"{self.name}: closed")
        self.cwd = None
        if self.platform.ready:
            self._spawn(self._remove_self())
        return f"Closed. {kept} This worker removes itself from the canvas in a moment."

    async def _remove_self(self):
        await asyncio.sleep(5)
        try:
            await self.platform.acall("DELETE", f"/api/v2/agents/{self.config.agent_id}")
        except Exception as e:
            logger.warning("could not delete this session worker: %s", e)
            return
        self._shutdown_event.set()

    def _port(self) -> int:
        return 3000 + 10 * self.slot

    def _url(self) -> str:
        return f"http://localhost:{self._port()}{self.state.get('app_path') or '/'}"

    def _own_app(self) -> bool:
        pid = self.state.get("app_pid")
        if not pid:
            return False
        if self.proc is not None and self.proc.pid == pid:
            self.proc.poll()
        return group_alive(pid)

    def _set_app(self, status: str, note: str = "", **fields) -> str:
        self.state.update({"app_state": status, "app_note": note[:3000], **{f"app_{k}": v for k, v in fields.items()}})
        if status != "running":
            self.state["app_blocked"] = ""
        self.save_state()
        self._publish()
        return note

    def _running(self):
        own = self._own_app()
        self._set_app("running", adopted=not own, **({} if own else {"pid": None}))
        self._spawn(self._check_frame())

    def _check_app(self):
        if self.starting:
            return
        status, adopted, listening = self.state.get("app_state"), self.state.get("app_adopted"), port_listening(self._port())
        if listening:
            if status != "running" or bool(adopted) == self._own_app():
                self._running()
        elif self._own_app():
            if status == "running":
                self._set_app("starting", f"Nothing answers on port {self._port()} right now. The app may be rebuilding.")
        elif status == "running" and adopted:
            self._set_app("stopped", f"The server that was answering on port {self._port()} has stopped.", adopted=False)
        elif status in ("running", "starting"):
            tail = log_tail(self.config.data_dir / "app.log")
            self._set_app("failed", f"The app stopped on its own.\n```\n{tail}\n```", pid=None)

    async def _check_frame(self):
        blocked = await asyncio.to_thread(frame_refusal, self._url())
        if self.cwd is not None and self.state.get("app_state") == "running" and blocked != (self.state.get("app_blocked") or ""):
            self.state["app_blocked"] = blocked
            self.save_state()
            self._publish()

    async def _run_logged(self, command: str, env: dict, log: Path, timeout: int) -> int:
        with open(log, "ab") as out:
            out.write(f"\n$ {command}\n".encode())
            out.flush()
            proc = await asyncio.create_subprocess_shell(command, cwd=str(self.cwd), env=env, stdout=out, stderr=subprocess.STDOUT, executable="/bin/bash")
            try:
                return await asyncio.wait_for(proc.wait(), timeout)
            except asyncio.TimeoutError:
                proc.kill()
                return -1

    async def _up(self):
        self.starting = True
        try:
            await self._start_app()
        except Exception as e:
            logger.exception("up failed")
            self._set_app("failed", f"Starting the app failed: {e}", pid=None, adopted=False)
        finally:
            self.starting = False
        self._publish()

    async def _start_app(self):
        port = self._port()
        self.state["app_stopped"] = False
        if port_listening(port):
            return self._running()
        if self._own_app():
            return self._set_app("starting", f"The app was already started, but nothing answers on port {port} yet. It may still be building.")
        self._set_app("starting", f"Starting the app on port {port}.", pid=None, adopted=False)
        commands = {"setup": SETUP_COMMAND, "up": UP_COMMAND} if UP_COMMAND else detect_app(self.cwd)
        if not commands["up"]:
            return self._set_app("failed", NO_COMMAND)
        await asyncio.to_thread(adopt_shell_path)
        env = {**os.environ, **slot_env(self.slot)}
        log = self.config.data_dir / "app.log"
        for key, command, doing in (("setup_done", commands["setup"], "Installing dependencies"), ("seed_done", SEED_COMMAND, "Preparing this session's data")):
            if not command or self.state.get(key) == command:
                continue
            self._set_app("starting", f"{doing}. The first time can take a few minutes.")
            code = await self._run_logged(command, env, log, SETUP_TIMEOUT_SECONDS)
            if code != 0:
                return self._set_app("failed", f"{doing} failed (`{command}`, exit {code}):\n```\n{log_tail(log)}\n```")
            self.state[key] = command
        if port_listening(port):
            return self._running()
        with open(log, "ab") as out:
            out.write(f"\n$ {commands['up']}\n".encode())
        proc = subprocess.Popen(commands["up"], shell=True, executable="/bin/bash", cwd=str(self.cwd), env=env, stdout=open(log, "ab"), stderr=subprocess.STDOUT, start_new_session=True)
        self.proc = proc
        self._set_app("starting", f"Starting the app on port {port}.", pid=proc.pid)
        waited = 0.0
        while waited < APP_START_SECONDS and self._own_app() and not port_listening(port):
            await asyncio.sleep(0.5)
            waited += 0.5
        if port_listening(port):
            return self._running()
        if not self._own_app():
            return self._set_app("failed", f"The app exited (`{commands['up']}`, code {proc.returncode}):\n```\n{log_tail(log)}\n```", pid=None)
        return self._set_app("starting", f"Started `{commands['up']}`, but nothing answers on port {port} yet. It may still be building.")

    async def _down(self) -> str:
        port = self._port()
        if DOWN_COMMAND:
            await asyncio.to_thread(subprocess.run, DOWN_COMMAND, shell=True, cwd=str(self.cwd), env={**os.environ, **slot_env(self.slot)}, timeout=300)
        pid = self.state.get("app_pid")
        if self._own_app():
            try:
                os.killpg(pid, signal.SIGTERM)
                for _ in range(25):
                    if not self._own_app():
                        break
                    await asyncio.sleep(0.2)
                if self._own_app():
                    os.killpg(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            except OSError as e:
                return f"Could not stop the app (pid {pid}): {e}"
        for _ in range(15):
            if not port_listening(port):
                break
            await asyncio.sleep(0.2)
        self.state["app_stopped"] = True
        if port_listening(port):
            note = f"Port {port} is still answering. Dispatcher did not start that server, so Stop app cannot stop it: stop it where it was started. It stays shown here while it runs."
            self._set_app("running", pid=None, adopted=True)
            return note
        self._set_app("stopped", pid=None, adopted=False)
        return "App stopped."

    def _view(self, closed: bool = False) -> dict:
        env = slot_env(self.slot)
        view = {
            "name": self.name, "repo": str(self.repo), "base": BASE_BRANCH, "closed": closed,
            "slot": self.slot, "port": int(env["PORT"]), "api_port": int(env["API_PORT"]), "pr_url": self.state.get("pr_url"), "pr_state": self.state.get("pr_state") or "",
            "busy": self.busy, "doing": self.doing if self.busy else "", "asked": self.state.get("asked") or "",
            "answer": "" if self.busy else self.state.get("answer") or "",
        }
        if closed or self.cwd is None:
            return view
        ahead, behind = self._ahead_behind()
        running = self.state.get("app_state") == "running"
        view.update({
            "path": str(self.cwd), "branch": run_git(self.cwd, "rev-parse", "--abbrev-ref", "HEAD"),
            "dirty": len([l for l in run_git(self.cwd, "status", "--porcelain").splitlines() if l.strip()]),
            "ahead": ahead, "behind": behind,
            "app_url": self._url() if running else None, "app_path": self.state.get("app_path") or "/",
            "app_state": self.state.get("app_state") or "stopped", "app_note": self.state.get("app_note") or "",
            "app_adopted": bool(running and self.state.get("app_adopted")), "app_blocked": (self.state.get("app_blocked") or "") if running else "",
            "shots_url": f"http://localhost:{self.shots_port}" if self.shots_port else "",
            "shots": sorted(f.name for f in self.shots.glob("*.png"))[-6:],
        })
        return view

    def _line(self) -> str:
        v = self._view()
        dirty = f"{v['dirty']} changed file(s)" if v["dirty"] else "clean"
        app = f"app at {v['app_url']}" if v["app_url"] else f"app {v['app_state']}"
        pr = f", PR {v['pr_url']}" if v["pr_url"] else ""
        return f"On `{v['branch']}` in {v['path']}: {dirty}, {v['ahead']} ahead / {v['behind']} behind `{BASE_BRANCH}`, ports {v['port']}/{v['api_port']}, {app}{pr}."

    def _publish(self, force: bool = False):
        if self.cwd is None:
            return
        self._check_app()
        self.drawn = asyncio.get_running_loop().time()
        view = self._view()
        if not force and view == self.state.get("view"):
            return
        self.state["view"] = view
        self.save_state()
        self.record("session", view, title=f"{self.name}: {'working' if view['busy'] else 'app ' + view['app_state']} on {view['branch']}")

    @phase(every_minutes=1)
    async def observe(self):
        if self.cwd is not None and not self.busy:
            self.ticks = getattr(self, "ticks", -1) + 1
            if self.ticks % PR_CHECK_TICKS == 0:
                await asyncio.to_thread(self._check_pr)
        self._publish()


if __name__ == "__main__":
    asyncio.run(Session().run())
