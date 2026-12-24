"""
Dev Lead: one board for every worktree of a repository.

Reads DEV_REPO's git worktrees and pull requests and reports, for all of them at once:
where each branch stands, which worktrees are changing the same files, which pull request
to land first, and which worktrees are finished and can go. It never edits a branch. The
only thing it changes is removing a worktree, and only on `remove <name>`.

Commands: status | conflicts | order | cleanup | remove <name> | refresh.
"""

import asyncio
import fcntl
import json
import logging
import os
import re
import socket
import subprocess
from datetime import datetime, timezone
from itertools import combinations
from pathlib import Path

from dispatchkit import Agent, phase

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

REPO = os.environ.get("DEV_REPO", "").strip()
BASE_BRANCH = os.environ.get("DEV_BASE_BRANCH", "main").strip() or "main"
SLOTS_FILE = Path.home() / ".dispatchkit" / "dev-slots.json"
STALE_DAYS = 14
FETCH_EVERY_TICKS = 5
PR_FIELDS = "number,title,url,state,isDraft,headRefName,headRefOid,mergeable,statusCheckRollup"
FAILED_CHECKS = {"FAILURE", "ERROR", "TIMED_OUT", "CANCELLED", "ACTION_REQUIRED", "STARTUP_FAILURE"}
SHOWN_FILES = 8
MAX_LISTED = 40
LABELS = {"merged": "merged", "empty": "nothing new", "in review": "in review", "in progress": "in progress"}


def run_cmd(cwd, args, timeout=120):
    try:
        proc = subprocess.run(args, cwd=str(cwd), capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, "", str(e)
    return proc.returncode, (proc.stdout or "").strip(), (proc.stderr or "").strip()


def git(cwd, *args, timeout=120):
    return run_cmd(cwd, ["git", *args], timeout)


def lines(text):
    return [l for l in text.splitlines() if l.strip()]


def port_listening(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", port)) == 0


def slot_of(path: str):
    try:
        return json.loads(SLOTS_FILE.read_text() or "{}").get(path)
    except (OSError, ValueError):
        return None


def release_slot(path: str):
    if not SLOTS_FILE.is_file():
        return
    with open(SLOTS_FILE, "r+") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            claims = json.loads(f.read() or "{}")
        except ValueError:
            return
        if claims.pop(path, None) is None:
            return
        f.seek(0)
        f.truncate()
        f.write(json.dumps(claims, indent=2))


def checks_state(rollup) -> str:
    results = [(c.get("conclusion") or c.get("state") or c.get("status") or "").upper() for c in rollup or []]
    if not results:
        return "none"
    if any(r in FAILED_CHECKS for r in results):
        return "failing"
    if any(r in ("PENDING", "QUEUED", "IN_PROGRESS", "EXPECTED", "WAITING", "REQUESTED") for r in results):
        return "running"
    return "passing"


def shown(files, limit=SHOWN_FILES):
    files = sorted(files)
    more = len(files) - limit
    return ", ".join(files[:limit]) + (f" and {more} more" if more > 0 else "")


class Lead(Agent):
    async def setup(self):
        self.load_state()
        self.repo = None
        self.ticks = -1
        self.board = None
        repo = Path(REPO).expanduser().resolve() if REPO else None
        if not repo or not repo.is_dir() or git(repo, "rev-parse", "--git-dir")[0] != 0:
            self.needs_setup("DEV_REPO", "DEV_REPO must be the path of a git repository on this machine")
            return
        top = git(repo, "worktree", "list", "--porcelain")[1].splitlines()
        self.repo = Path(top[0].split(" ", 1)[1]) if top and top[0].startswith("worktree ") else repo
        self.clear_needs_setup()
        await asyncio.to_thread(self._refresh, True)
        self._publish(force=True)

    def _base_ref(self, fetch: bool) -> str:
        if fetch:
            git(self.repo, "fetch", "--quiet", "origin", BASE_BRANCH, timeout=300)
        remote = f"origin/{BASE_BRANCH}"
        return remote if git(self.repo, "rev-parse", "--verify", "--quiet", remote)[0] == 0 else BASE_BRANCH

    def _pull_requests(self):
        code, out, err = run_cmd(self.repo, ["gh", "pr", "list", "--state", "all", "--limit", "200", "--json", PR_FIELDS], timeout=90)
        if code != 0:
            return None, (err or out or "gh failed").splitlines()[-1][:200]
        try:
            found = json.loads(out or "[]")
        except ValueError:
            return None, "gh returned something that is not JSON"
        by_branch = {}
        rank = {"OPEN": 2, "MERGED": 1, "CLOSED": 0}
        for pr in found:
            held = by_branch.get(pr["headRefName"])
            if not held or (rank.get(pr["state"], 0), pr["number"]) > (rank.get(held["state"], 0), held["number"]):
                by_branch[pr["headRefName"]] = pr
        return by_branch, ""

    def _worktrees(self):
        found, current = [], {}
        for line in git(self.repo, "worktree", "list", "--porcelain")[1].splitlines() + [""]:
            if not line:
                if current.get("path") and not current.get("bare"):
                    found.append(current)
                current = {}
                continue
            key, _, value = line.partition(" ")
            if key == "worktree":
                current["path"] = value
            elif key == "branch":
                current["branch"] = value.replace("refs/heads/", "", 1)
            elif key in ("bare", "prunable"):
                current["bare"] = True
        return [w for w in found if Path(w["path"]) != self.repo and Path(w["path"]).is_dir()]

    def _row(self, tree, base, prs):
        path = tree["path"]
        branch = tree.get("branch") or ""
        dirty = [l[3:].split(" -> ")[-1].strip('"') for l in lines(git(path, "status", "--porcelain")[1])]
        counts = git(path, "rev-list", "--left-right", "--count", f"{base}...HEAD")[1].split()
        behind, ahead = (int(counts[0]), int(counts[1])) if len(counts) == 2 else (0, 0)
        committed = lines(git(path, "diff", "--name-only", f"{base}...HEAD")[1])
        tip = git(path, "rev-parse", "HEAD")[1]
        subject = git(path, "log", "-1", "--format=%s")[1]
        stamp = git(path, "log", "-1", "--format=%ct")[1]
        idle_days = int((datetime.now(timezone.utc).timestamp() - int(stamp)) // 86400) if stamp.isdigit() else 0
        pr = (prs or {}).get(branch) if branch else None
        landed = bool(pr and pr["state"] == "MERGED" and pr.get("headRefOid") == tip)
        if landed or (pr and pr["state"] == "MERGED" and not ahead):
            state = "merged"
        elif not ahead and not dirty:
            state = "empty"
        elif pr and pr["state"] == "OPEN":
            state = "in review"
        else:
            state = "in progress"
        conflicts_base = []
        if state in ("in review", "in progress") and behind and ahead:
            code, out, _ = git(path, "merge-tree", "--write-tree", "--name-only", "--no-messages", base, "HEAD")
            conflicts_base = lines(out)[1:] if code == 1 else []
        slot = slot_of(path)
        row = {
            "name": Path(path).name, "path": path, "branch": branch or "(detached)", "tip": tip, "state": state,
            "doing": (pr["title"] if pr and state != "empty" else subject if ahead else "No commits yet")[:160],
            "ahead": ahead, "behind": behind, "dirty": len(dirty), "idle_days": idle_days,
            "stale": state in ("in progress", "empty") and not dirty and idle_days >= STALE_DAYS,
            "files": sorted(set(committed) | set(dirty)) if state in ("in review", "in progress") else [],
            "conflicts_base": conflicts_base,
            "pr": pr and {
                "number": pr["number"], "url": pr["url"], "state": pr["state"].lower(), "draft": bool(pr.get("isDraft")),
                "mergeable": (pr.get("mergeable") or "").lower(), "checks": checks_state(pr.get("statusCheckRollup")),
            },
            "app_running": bool(slot and port_listening(3000 + 10 * slot)),
        }
        row["removable"] = state in ("merged", "empty") and not dirty and not row["app_running"]
        return row

    def _overlaps(self, rows):
        found = []
        active = [r for r in rows if r["files"]]
        for a, b in combinations(active, 2):
            shared = sorted(set(a["files"]) & set(b["files"]))
            if not shared:
                continue
            code, out, _ = git(self.repo, "merge-tree", "--write-tree", "--name-only", "--no-messages", a["tip"], b["tip"])
            clash = lines(out)[1:] if code == 1 else []
            found.append({"a": a["name"], "b": b["name"], "count": len(shared), "files": shared[:MAX_LISTED], "conflict": clash[:MAX_LISTED]})
        return sorted(found, key=lambda o: (not o["conflict"], -o["count"], o["a"], o["b"]))

    def _order(self, rows, overlaps):
        shares = {}
        for o in overlaps:
            shares.setdefault(o["a"], {})[o["b"]] = o
            shares.setdefault(o["b"], {})[o["a"]] = o
        ready, blocked = [], []
        for r in rows:
            pr = r["pr"]
            if r["state"] != "in review":
                continue
            why = []
            if pr["draft"]:
                why.append("still a draft")
            if r["conflicts_base"] or pr["mergeable"] == "conflicting":
                why.append(f"conflicts with {BASE_BRANCH}")
            if pr["checks"] == "failing":
                why.append("checks failing")
            if r["dirty"]:
                why.append(f"{r['dirty']} uncommitted file(s)")
            entry = {"name": r["name"], "pr": pr["number"], "url": pr["url"], "checks": pr["checks"], "files": len(r["files"])}
            if why:
                blocked.append({**entry, "why": ", ".join(why)})
                continue
            touching = shares.get(r["name"], {})
            entry["clashes"] = sum(1 for o in touching.values() if o["conflict"])
            entry["shared"] = len(touching)
            entry["then_sync"] = sorted(
                ({"name": other, "files": o["count"], "conflict": bool(o["conflict"])} for other, o in touching.items()),
                key=lambda s: (not s["conflict"], s["name"]),
            )
            ready.append(entry)
        ready.sort(key=lambda e: (e["checks"] != "passing", e["clashes"], e["shared"], e["files"], e["pr"]))
        return ready, blocked

    def _refresh(self, fetch: bool):
        base = self._base_ref(fetch)
        prs, pr_error = self._pull_requests()
        rows = sorted((self._row(t, base, prs) for t in self._worktrees()), key=lambda r: r["name"])
        overlaps = self._overlaps(rows)
        ready, blocked = self._order(rows, overlaps)
        self.board = {
            "repo": str(self.repo), "base": base, "pr_error": pr_error, "stale_days": STALE_DAYS,
            "worktrees": [{k: v for k, v in r.items() if k != "files"} | {"changed": len(r["files"])} for r in rows],
            "overlaps": overlaps, "order": ready, "blocked": blocked,
        }

    def _publish(self, force: bool = False):
        if self.board is None or (not force and self.board == self.state.get("board")):
            return
        known = set(self.state.get("clashes") or [])
        clashes = {f"{o['a']}|{o['b']}" for o in self.board["overlaps"] if o["conflict"]}
        for o in self.board["overlaps"]:
            if o["conflict"] and f"{o['a']}|{o['b']}" not in known:
                self.record("conflict", o, alert="info", title=f"{o['a']} and {o['b']} conflict")
        self.state["clashes"] = sorted(clashes)
        self.state["board"] = self.board
        self.save_state()
        b = self.board
        self.record("board", b, title=f"{len(b['worktrees'])} worktrees, {len(clashes)} conflicting pair(s), {len(b['order'])} ready to merge")

    def _find(self, name):
        return next((r for r in self.board["worktrees"] if r["name"] == name or r["branch"] == name), None)

    def _status(self) -> str:
        rows = self.board["worktrees"]
        if not rows:
            return f"No worktrees of {self.repo} besides the main checkout."
        out = [f"{len(rows)} worktree(s) of {self.repo}, against `{self.board['base']}`:"]
        for r in rows:
            pr = f", PR #{r['pr']['number']} {r['pr']['state']}" if r["pr"] else ""
            dirty = f", {r['dirty']} uncommitted" if r["dirty"] else ""
            out.append(f"- `{r['name']}` {LABELS[r['state']]}: {r['ahead']} ahead / {r['behind']} behind{dirty}{pr}. {r['doing']}")
        if self.board["pr_error"]:
            out.append(f"Pull requests could not be read: {self.board['pr_error']}")
        return "\n".join(out)

    def _conflicts(self) -> str:
        overlaps = self.board["overlaps"]
        against_base = [r for r in self.board["worktrees"] if r["conflicts_base"]]
        if not overlaps and not against_base:
            return "No two worktrees are changing the same files."
        out = []
        for r in against_base:
            out.append(f"- `{r['name']}` conflicts with `{BASE_BRANCH}` in {shown(r['conflicts_base'])}")
        for o in overlaps:
            if o["conflict"]:
                out.append(f"- `{o['a']}` and `{o['b']}` conflict in {shown(o['conflict'])}")
            else:
                out.append(f"- `{o['a']}` and `{o['b']}` both change {shown(o['files'])} (merges cleanly so far)")
        return "\n".join(out)

    def _order_text(self) -> str:
        ready, blocked = self.board["order"], self.board["blocked"]
        if not ready and not blocked:
            return "No open pull requests from these worktrees."
        out = []
        for i, e in enumerate(ready, 1):
            after = ", ".join(f"`{s['name']}`" + (" (will conflict)" if s["conflict"] else "") for s in e["then_sync"])
            out.append(f"{i}. `{e['name']}` PR #{e['pr']} (checks {e['checks']}, {e['files']} files)" + (f"; then sync {after}" if after else ""))
        for e in blocked:
            out.append(f"- Not ready: `{e['name']}` PR #{e['pr']}: {e['why']}")
        return "\n".join(out)

    def _cleanup(self) -> str:
        rows = self.board["worktrees"]
        done = [r for r in rows if r["state"] in ("merged", "empty")]
        stale = [r for r in rows if r["stale"] and r["state"] == "in progress"]
        if not done and not stale:
            return "Nothing to clean up."
        out = []
        for r in done:
            why = "is merged" if r["state"] == "merged" else f"has nothing that is not in `{BASE_BRANCH}`"
            if r["dirty"]:
                out.append(f"- `{r['name']}` {why}, but has {r['dirty']} uncommitted or new file(s); it is kept until they are committed or discarded")
            elif r["app_running"]:
                out.append(f"- `{r['name']}` {why}, but its app is still running; close it from its own worker page")
            else:
                out.append(f"- `{r['name']}` {why}: `remove {r['name']}`")
        out += [f"- `{r['name']}` has had no commits for {r['idle_days']} days and is not merged; it is kept" for r in stale]
        return "\n".join(out)

    def _remove(self, name: str) -> str:
        self._refresh(True)
        row = self._find(name)
        if not row:
            return f"No worktree called `{name}`. `status` lists them."
        if row["dirty"]:
            return f"`{row['name']}` has {row['dirty']} uncommitted or new file(s). Commit or discard them first; nothing was removed."
        if row["app_running"]:
            return f"`{row['name']}` still has its app running. Close it from its own worker page; nothing was removed."
        if row["state"] not in ("merged", "empty"):
            return f"`{row['name']}` has {row['ahead']} commit(s) that are not in `{BASE_BRANCH}`. Merge it first; nothing was removed."
        code, out, err = git(self.repo, "worktree", "remove", row["path"])
        if code != 0:
            return f"Could not remove the worktree: {(err or out)[:300]}"
        release_slot(row["path"])
        note = "The branch is kept."
        branch = row["branch"]
        if branch not in ("(detached)", BASE_BRANCH) and git(self.repo, "branch", "-D", branch)[0] == 0:
            note = f"Local branch `{branch}` is deleted too."
        self.record("removed", {"name": row["name"], "branch": branch, "state": row["state"]}, title=f"Removed {row['name']}")
        self._refresh(False)
        return f"Removed `{row['name']}` ({LABELS[row['state']]}). {note}"

    async def on_command(self, command: dict):
        text = (command.get("text") or "").strip()
        if self.repo is None:
            return "This worker is waiting for configuration. Set DEV_REPO to the path of a git repository on this machine."
        word, _, rest = text.partition(" ")
        word, rest = word.lower(), rest.strip()
        if word == "remove":
            if not re.match(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,100}$", rest):
                return "Say which worktree: `remove <name>`."
            reply = await asyncio.to_thread(self._remove, rest)
            self._publish()
            return reply
        if word == "refresh":
            await asyncio.to_thread(self._refresh, True)
            self._publish()
            return self._status()
        if word == "conflicts":
            return self._conflicts()
        if word == "order":
            return self._order_text()
        if word == "cleanup":
            return self._cleanup()
        if not text or word == "status":
            return self._status()
        return "Commands: `status`, `conflicts`, `order`, `cleanup`, `remove <name>`, `refresh`."

    @phase(every_minutes=1)
    async def observe(self):
        if self.repo is None:
            return
        self.ticks += 1
        await asyncio.to_thread(self._refresh, self.ticks % FETCH_EVERY_TICKS == 0)
        self._publish()


if __name__ == "__main__":
    asyncio.run(Lead().run())
