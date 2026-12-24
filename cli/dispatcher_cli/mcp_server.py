"""Minimal MCP stdio server over the dispatcher API — no SDK dependency.

Speaks newline-delimited JSON-RPC 2.0: initialize, tools/list, tools/call.
Register with Claude Code as: claude mcp add dispatcher -- dispatcher mcp
"""
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from .api import ApiError, Client

PROTOCOL_VERSION = "2024-11-05"

TOOLS = [
    {
        "name": "get_target",
        "description": "Which dispatcher instance this server acts on (production bills real agent-minutes on start). Call before creating or starting anything.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "authoring_guide",
        "description": "The worker authoring contract and build-test loop: SDK rules, files in/out, the ui/index.html bridge and visual standard. Read before writing worker code.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "upload_file",
        "description": "Upload a local file into the worker's data/uploads/ (what a user does through the interface). Use it to give a worker test fixtures.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "agent_id": {"type": "string"},
                "path": {"type": "string", "description": "Absolute path of the local file"},
                "name": {"type": "string", "description": "Name to store it under; defaults to the file's basename"},
            },
            "required": ["agent_id", "path"],
        },
    },
    {
        "name": "list_uploads",
        "description": "Files uploaded to the worker (data/uploads/)",
        "inputSchema": {"type": "object", "properties": {"agent_id": {"type": "string"}}, "required": ["agent_id"]},
    },
    {
        "name": "delete_upload",
        "description": "Remove one uploaded file from the worker",
        "inputSchema": {
            "type": "object",
            "properties": {"agent_id": {"type": "string"}, "name": {"type": "string"}},
            "required": ["agent_id", "name"],
        },
    },
    {
        "name": "list_outputs",
        "description": "Files the worker has published (data/out/), e.g. generated spreadsheets",
        "inputSchema": {"type": "object", "properties": {"agent_id": {"type": "string"}}, "required": ["agent_id"]},
    },
    {
        "name": "download_output",
        "description": "Save one published file to a local path so it can be inspected",
        "inputSchema": {
            "type": "object",
            "properties": {
                "agent_id": {"type": "string"},
                "name": {"type": "string"},
                "dest": {"type": "string", "description": "Local directory or file path to save to"},
            },
            "required": ["agent_id", "name", "dest"],
        },
    },
    {
        "name": "dev_sessions",
        "description": "Claude Dev: list the sessions on a repository. Each session is one worker (a hex) with its own git worktree, branch, app ports and running app. Returns, per session: name, agent_id, worktree path, branch, ports, app address and state, commits ahead, uncommitted files, pull request, and whether it is running.",
        "inputSchema": {"type": "object", "properties": {"repo": {"type": "string", "description": "Path of the repository on this machine; defaults to the repository this MCP server was started in"}}},
    },
    {
        "name": "dev_start_session",
        "description": "Claude Dev: start a session on a repository: a new worker (hex) with its own git worktree at <repo>.worktrees/<name> on branch <name>, its own app ports, and that branch's app started and shown in the worker's page. Returns the worktree path, branch, ports and app address; do the work for that task in that worktree. The session runs on the user's own computer (the Dispatcher desktop app, or `dispatcher run --remote <id>`).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Session and branch name (letters, numbers, dashes, dots)"},
                "repo": {"type": "string", "description": "Path of the repository on this machine; defaults to the repository this MCP server was started in"},
                "base": {"type": "string", "description": "Name of the base the new worker goes in (created if missing); defaults to `<repository folder>-development`"},
            },
            "required": ["name"],
        },
    },
    {
        "name": "dev_send",
        "description": "Claude Dev: send a session one of its commands: `up` (start its app on its own ports), `down`, `sync` (bring the branch up to date with the base), `pr` (rebase, push, open or update the pull request), `open <path>` (the page its app window shows), `shot [path]` (a screenshot of that page), `stop`, `status`. Any other text is a request for the session's own Claude Code, which works in the session's worktree (make a change, show a demo, take screenshots, open the pull request). Read the outcome with dev_sessions or agent_chat on the session's agent_id.",
        "inputSchema": {
            "type": "object",
            "properties": {"session": {"type": "string"}, "text": {"type": "string"}, "repo": {"type": "string", "description": "Path of the repository on this machine; defaults to the repository this MCP server was started in"}},
            "required": ["session", "text"],
        },
    },
    {
        "name": "dev_close_session",
        "description": "Claude Dev: close a session: stops its app, removes its worktree (refused while it has uncommitted changes), frees its ports, keeps its branch, and deletes its worker.",
        "inputSchema": {"type": "object", "properties": {"session": {"type": "string"}, "repo": {"type": "string", "description": "Path of the repository on this machine; defaults to the repository this MCP server was started in"}}, "required": ["session"]},
    },
    {
        "name": "send_command",
        "description": "Send a chat command to the worker's inbox (handled by on_command while it runs); read the reply with agent_chat",
        "inputSchema": {
            "type": "object",
            "properties": {"agent_id": {"type": "string"}, "text": {"type": "string"}},
            "required": ["agent_id", "text"],
        },
    },
    {
        "name": "agent_chat",
        "description": "Recent chat between the user and the worker, including the worker's replies to commands",
        "inputSchema": {
            "type": "object",
            "properties": {"agent_id": {"type": "string"}, "limit": {"type": "integer"}},
            "required": ["agent_id"],
        },
    },
    {
        "name": "list_agents",
        "description": "List the user's dispatcher.build agents with status",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "create_agent",
        "description": (
            "Create a new worker (blank, or from a catalog template_id). Returns the manifest with its id. "
            "New workers get an hourly interval schedule; use set_agent_schedule to change it. "
            "Typical flow: create_agent -> write_file (main.py etc.) -> set_agent_env (keys) -> "
            "set_agent_schedule -> start_agent -> agent_logs / agent_records."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "1-80 chars"},
                "template_id": {"type": "string", "description": "Catalog agent to copy (e.g. site-sentinel); omit for a blank DispatchKit skeleton"},
                "base_id": {"type": "string", "description": "Place the worker in this base/department (see list_bases); defaults to the first base"},
                "goal": {"type": "string", "description": "One-paragraph statement of what the worker is for"},
                "env_vars": {"type": "object", "additionalProperties": {"type": "string"}, "description": "Initial env vars / secrets"},
                "cpu_limit": {"type": "number", "description": "vCPU, default 0.25, max 4"},
                "memory_limit_mb": {"type": "integer", "description": "Default 512, 128-30720"},
            },
            "required": ["name"],
        },
    },
    {
        "name": "list_bases",
        "description": "List the user's bases/departments on the canvas (id, name, description, color)",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "create_base",
        "description": "Create a new base/department on the canvas; pass its id as base_id to create_agent",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "1-60 chars"},
                "description": {"type": "string", "description": "Up to 200 chars; defaults to '<name> department'"},
                "color": {"type": "string", "description": "#rrggbb hex"},
            },
            "required": ["name"],
        },
    },
    {
        "name": "move_agent",
        "description": "Move a worker to another base/department on the canvas. Only where it is shown changes; code, data, schedule and run state are untouched.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "agent_id": {"type": "string"},
                "base": {"type": "string", "description": "The target base's id, or its exact name (case-insensitive); see list_bases"},
            },
            "required": ["agent_id", "base"],
        },
    },
    {
        "name": "delete_base",
        "description": "Delete a base/department. Its workers are never deleted or stopped: they move to move_to, which is required when the base has workers. The last remaining base cannot be deleted.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "base_id": {"type": "string", "description": "Id of the base to delete (see list_bases)"},
                "move_to": {"type": "string", "description": "Id of the base that takes this base's workers"},
            },
            "required": ["base_id"],
        },
    },
    {
        "name": "delete_agent",
        "description": "Stop and permanently delete a worker, its files, data and schedule",
        "inputSchema": {
            "type": "object",
            "properties": {"agent_id": {"type": "string"}},
            "required": ["agent_id"],
        },
    },
    {
        "name": "get_agent_manifest",
        "description": "Read a worker's agent.json (goal, commands, tick_interval, tags, resources; secret env values masked)",
        "inputSchema": {
            "type": "object",
            "properties": {"agent_id": {"type": "string"}},
            "required": ["agent_id"],
        },
    },
    {
        "name": "update_agent_manifest",
        "description": "Update the editable manifest fields: name (renames the worker everywhere, 1-80 characters), goal, commands, tick_interval (5-86400 seconds), tags, inputs (agent links; prefer link_agents/unlink_agents)",
        "inputSchema": {
            "type": "object",
            "properties": {
                "agent_id": {"type": "string"},
                "name": {"type": "string"},
                "goal": {"type": "string"},
                "commands": {
                    "type": "array",
                    "items": {"type": "object"},
                    "description": "Chat commands the worker handles in on_command(), e.g. [{\"name\": \"status\", \"description\": \"...\"}]",
                },
                "tick_interval": {"type": "number"},
                "tags": {"type": "array", "items": {"type": "string"}},
                "inputs": {"type": "array", "items": {"type": "object"}, "description": "[{agent_id, as}] linked sources; replaces the whole list"},
            },
            "required": ["agent_id"],
        },
    },
    {
        "name": "link_agents",
        "description": (
            "Link a source worker to a target worker so files the source publishes (self.publish(name, content) -> data/out/) "
            "are copied into the target's data/in/<as>/ before every start or scheduled wake. Both workers must be yours. "
            "The target reads them with self.input_path(as, name) or any relative path under data/in/<as>/."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "agent_id": {"type": "string", "description": "The target (receiving) worker"},
                "source_agent_id": {"type": "string", "description": "The worker whose data/out/ is shared"},
                "as": {"type": "string", "description": "Folder name under data/in/, lowercase letters/digits/-/_ (e.g. harvester)"},
            },
            "required": ["agent_id", "source_agent_id", "as"],
        },
    },
    {
        "name": "unlink_agents",
        "description": "Remove a link by its folder name; the target's data/in/<as>/ is cleared on the next sync",
        "inputSchema": {
            "type": "object",
            "properties": {"agent_id": {"type": "string"}, "as": {"type": "string"}},
            "required": ["agent_id", "as"],
        },
    },
    {
        "name": "list_agent_inputs",
        "description": "Show a worker's links: linked sources, files that have landed in data/in/, what it publishes in data/out/, and the last sync report",
        "inputSchema": {
            "type": "object",
            "properties": {"agent_id": {"type": "string"}},
            "required": ["agent_id"],
        },
    },
    {
        "name": "sync_agent_inputs",
        "description": "Copy linked sources' published files into a worker now (also happens automatically before every start/wake)",
        "inputSchema": {
            "type": "object",
            "properties": {"agent_id": {"type": "string"}},
            "required": ["agent_id"],
        },
    },
    {
        "name": "get_agent_env",
        "description": "Read a worker's env vars (secret values masked) and container resources",
        "inputSchema": {
            "type": "object",
            "properties": {"agent_id": {"type": "string"}},
            "required": ["agent_id"],
        },
    },
    {
        "name": "set_agent_env",
        "description": (
            "Set env vars / secrets on a worker (API keys, BEDROCK_MODEL_ID, LLM_MAX_CALLS_PER_DAY, ...). "
            "Merges into existing vars by default. A running worker needs restart_agent to pick them up."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "agent_id": {"type": "string"},
                "env_vars": {"type": "object", "additionalProperties": {"type": "string"}},
                "merge": {"type": "boolean", "description": "false replaces the whole env map; default true"},
            },
            "required": ["agent_id", "env_vars"],
        },
    },
    {
        "name": "restart_agent",
        "description": "Restart a worker so code/env changes take effect. Pass recreate=true after changing requirements.txt",
        "inputSchema": {
            "type": "object",
            "properties": {"agent_id": {"type": "string"}, "recreate": {"type": "boolean"}},
            "required": ["agent_id"],
        },
    },
    {
        "name": "get_agent_schedule",
        "description": "Read a worker's run schedule",
        "inputSchema": {
            "type": "object",
            "properties": {"agent_id": {"type": "string"}},
            "required": ["agent_id"],
        },
    },
    {
        "name": "set_agent_schedule",
        "description": (
            "Set how a worker runs: 'interval' wakes it every every_minutes (5-10080) for one pass and stops "
            "(billed only while running; at_minute pins a time of day for daily+ intervals), "
            "'on_demand' never wakes it: start_agent (or its interface) runs it once and it exits, for input-output workers, "
            "'always_on' keeps the container resident (billed continuously), "
            "'local' marks it as run outside the platform (never woken, never billed)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "agent_id": {"type": "string"},
                "mode": {"type": "string", "enum": ["interval", "always_on", "on_demand", "local"]},
                "every_minutes": {"type": "integer"},
                "at_minute": {"type": "integer", "description": "Minutes after midnight UTC, 0-1439"},
            },
            "required": ["agent_id", "mode"],
        },
    },
    {
        "name": "list_files",
        "description": "List an agent's source files",
        "inputSchema": {
            "type": "object",
            "properties": {"agent_id": {"type": "string"}},
            "required": ["agent_id"],
        },
    },
    {
        "name": "read_file",
        "description": "Read one source file from an agent",
        "inputSchema": {
            "type": "object",
            "properties": {"agent_id": {"type": "string"}, "filename": {"type": "string"}},
            "required": ["agent_id", "filename"],
        },
    },
    {
        "name": "write_file",
        "description": "Write one source file to an agent (Python is syntax-checked server-side)",
        "inputSchema": {
            "type": "object",
            "properties": {
                "agent_id": {"type": "string"},
                "filename": {"type": "string"},
                "code": {"type": "string"},
            },
            "required": ["agent_id", "filename", "code"],
        },
    },
    {
        "name": "start_agent",
        "description": "Start the agent's hosted container (billed while running)",
        "inputSchema": {
            "type": "object",
            "properties": {"agent_id": {"type": "string"}},
            "required": ["agent_id"],
        },
    },
    {
        "name": "stop_agent",
        "description": "Stop the agent's hosted container",
        "inputSchema": {
            "type": "object",
            "properties": {"agent_id": {"type": "string"}},
            "required": ["agent_id"],
        },
    },
    {
        "name": "agent_status",
        "description": "Get an agent's runtime status",
        "inputSchema": {
            "type": "object",
            "properties": {"agent_id": {"type": "string"}},
            "required": ["agent_id"],
        },
    },
    {
        "name": "agent_logs",
        "description": "Get recent log lines from a running agent",
        "inputSchema": {
            "type": "object",
            "properties": {"agent_id": {"type": "string"}, "tail": {"type": "integer"}},
            "required": ["agent_id"],
        },
    },
    {
        "name": "agent_records",
        "description": "Get the structured records an agent has produced",
        "inputSchema": {
            "type": "object",
            "properties": {"agent_id": {"type": "string"}, "limit": {"type": "integer"}},
            "required": ["agent_id"],
        },
    },
]


DEV_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,60}$")


def _dev_repo(args):
    given = (args.get("repo") or "").strip()
    start = Path(os.path.expanduser(given)) if given else Path.cwd()
    try:
        common = subprocess.run(
            ["git", "-C", str(start), "rev-parse", "--path-format=absolute", "--git-common-dir"],
            capture_output=True, text=True, timeout=15,
        )
    except (OSError, subprocess.SubprocessError) as e:
        raise ValueError(f"could not run git in {start}: {e}")
    if common.returncode != 0:
        raise ValueError(f"{start} is not inside a git repository; pass `repo`")
    return Path(common.stdout.strip()).parent.resolve()


def _dev_workers(client, repo):
    agents = client.list_agents()
    agents = agents if isinstance(agents, list) else agents.get("agents", [])
    found = []
    for agent in agents:
        try:
            env = client.get_env(agent["id"]).get("env_vars", {})
            if not env.get("DEV_REPO") or env.get("DEV_ROLE") == "lead" or Path(os.path.expanduser(env["DEV_REPO"])).resolve() != repo:
                continue
            records = client.records(agent["id"], limit=20).get("records") or []
            alive = bool((client.status(agent["id"]).get("local") or {}).get("alive"))
        except ApiError:
            continue
        state = next((r.get("payload") or {} for r in records if r.get("kind") == "session"), {})
        name = env.get("DEV_SESSION") or state.get("name")
        if name and not state.get("closed"):
            found.append({**state, "name": name, "agent_id": agent["id"], "running": alive})
    return found


def _dev_worker(client, repo, name):
    worker = next((w for w in _dev_workers(client, repo) if w["name"] == name), None)
    if worker is None:
        raise ValueError(f"No Claude Dev session called `{name}` on {repo}. dev_sessions lists them; dev_start_session starts one.")
    return worker


def _dev_reply(client, agent_id, command_id, wait=30):
    deadline = time.time() + wait
    while time.time() < deadline:
        time.sleep(2)
        records = client.records(agent_id, limit=20).get("records") or []
        for record in records:
            if record.get("kind") == "reply" and (record.get("payload") or {}).get("reply_to") == command_id:
                return (record.get("payload") or {}).get("text")
    return None


def _dev_command(client, worker, text):
    command_id = (client.send_command(worker["agent_id"], text).get("command") or {}).get("id")
    reply = _dev_reply(client, worker["agent_id"], command_id) if command_id else None
    result = {"session": worker["name"], "agent_id": worker["agent_id"], "running": worker["running"], "reply": reply}
    if reply is None:
        result["note"] = "No answer yet. " + ("Read agent_chat on its id." if worker["running"] else
            "The worker is not running on any computer: open the Dispatcher desktop app, or run `dispatcher run --remote " + worker["agent_id"] + "`. The command stays queued until then.")
    return result


def _resolve_base(client, wanted):
    wanted = str(wanted or "").strip()
    bases = client.list_bases()
    if any(b.get("id") == wanted for b in bases):
        return wanted
    named = [b for b in bases if str(b.get("name", "")).strip().lower() == wanted.lower()]
    if len(named) == 1:
        return named[0]["id"]
    if named:
        raise ValueError(f"{len(named)} bases are named {wanted!r}; pass the base id instead (see list_bases)")
    raise ValueError(f"No base with the id or name {wanted!r} on this account (see list_bases)")


def _dev_base(client, repo, wanted=None):
    name = (wanted or "").strip()[:60] or f"{repo.name}-development"[:60]
    try:
        bases = client.list_bases()
        found = next((b for b in bases if str(b.get("name", "")).strip().lower() == name.lower()), None)
        if found:
            return found["id"]
        made = client.create_base(name, description=f"Work in progress on {repo.name}: one worktree, branch and running app per task")
        return (made.get("base") or made).get("id")
    except Exception:
        return None


def _dev_tool(client, name, args):
    repo = _dev_repo(args)
    if name == "dev_sessions":
        return {"repo": str(repo), "sessions": _dev_workers(client, repo)}
    session = (args.get("name" if name == "dev_start_session" else "session") or "").strip()
    if name == "dev_send":
        return _dev_command(client, _dev_worker(client, repo, session), args["text"].strip())
    if name == "dev_close_session":
        return _dev_command(client, _dev_worker(client, repo, session), "close")
    if not DEV_NAME.match(session):
        raise ValueError(f"`{session}` can't be a session name. Use letters, numbers, dashes or dots, for example `fix-login-redirect`.")
    if any(w["name"] == session for w in _dev_workers(client, repo)):
        raise ValueError(f"A session called `{session}` already exists on {repo}; dev_sessions shows where it is.")
    created = client.create_agent(session, template_id="claude-dev", env_vars={"DEV_REPO": str(repo), "DEV_SESSION": session}, base_id=_dev_base(client, repo, args.get("base")))
    agent_id = (created.get("agent") or created)["id"]
    client.set_schedule(agent_id, "local")
    result = {"agent_id": agent_id, "session": {"name": session, "branch": session, "path": f"{repo.parent}/{repo.name}.worktrees/{session}"}}
    deadline = time.time() + 45
    while time.time() < deadline:
        time.sleep(3)
        state = next((r.get("payload") or {} for r in client.records(agent_id, limit=20).get("records") or [] if r.get("kind") == "session"), None)
        if state:
            result["session"] = state
            return result
    result["note"] = (
        "The worker has not reported yet, so its ports are not known. It starts when the Dispatcher desktop app is open on this "
        f"computer, or with `dispatcher run --remote {agent_id}`; then call dev_sessions. The worktree appears at the path above once it starts."
    )
    return result


def call_tool(client, name, args):
    if name.startswith("dev_"):
        return _dev_tool(client, name, args)
    if name == "get_target":
        production = "dispatcher.build" in client.url
        return {
            "url": client.url,
            "environment": "production" if production else "development",
            "note": "start_agent bills real agent-minutes here" if production else "local instance; nothing here bills",
        }
    if name == "authoring_guide":
        return (Path(__file__).parent / "authoring_guide.md").read_text(encoding="utf-8")
    if name == "upload_file":
        return client.upload_file(args["agent_id"], args["path"], name=args.get("name"))
    if name == "list_uploads":
        return client.list_uploads(args["agent_id"])
    if name == "delete_upload":
        return client.delete_upload(args["agent_id"], args["name"])
    if name == "list_outputs":
        return client.list_outputs(args["agent_id"])
    if name == "download_output":
        return client.download_output(args["agent_id"], args["name"], args["dest"])
    if name == "send_command":
        return client.send_command(args["agent_id"], args["text"])
    if name == "agent_chat":
        return client.chat(args["agent_id"], limit=args.get("limit", 20))
    if name == "list_agents":
        return client.list_agents()
    if name == "create_agent":
        return client.create_agent(
            args["name"],
            template_id=args.get("template_id"),
            goal=args.get("goal"),
            env_vars=args.get("env_vars"),
            cpu_limit=args.get("cpu_limit"),
            memory_limit_mb=args.get("memory_limit_mb"),
            base_id=args.get("base_id"),
        )
    if name == "list_bases":
        return client.list_bases()
    if name == "delete_base":
        return client.delete_base(args["base_id"], move_to=args.get("move_to"))
    if name == "create_base":
        return client.create_base(args["name"], description=args.get("description"), color=args.get("color"))
    if name == "move_agent":
        return client.move_agent(args["agent_id"], _resolve_base(client, args["base"]))
    if name == "delete_agent":
        return client.delete_agent(args["agent_id"])
    if name == "get_agent_manifest":
        return client.get_manifest(args["agent_id"])
    if name == "update_agent_manifest":
        fields = {k: args[k] for k in ("name", "goal", "commands", "tick_interval", "tags", "inputs") if k in args}
        return client.update_manifest(args["agent_id"], fields)
    if name == "link_agents":
        return client.link_agents(args["agent_id"], args["source_agent_id"], args["as"])
    if name == "unlink_agents":
        return client.unlink_agents(args["agent_id"], args["as"])
    if name == "list_agent_inputs":
        return client.get_inputs(args["agent_id"])
    if name == "sync_agent_inputs":
        return client.sync_inputs(args["agent_id"])
    if name == "get_agent_env":
        return client.get_env(args["agent_id"])
    if name == "set_agent_env":
        return client.set_env(args["agent_id"], args["env_vars"], merge=args.get("merge", True))
    if name == "restart_agent":
        return client.restart(args["agent_id"], recreate=args.get("recreate", False))
    if name == "get_agent_schedule":
        return client.get_schedule(args["agent_id"])
    if name == "set_agent_schedule":
        return client.set_schedule(
            args["agent_id"], args["mode"],
            every_minutes=args.get("every_minutes"),
            at_minute=args.get("at_minute"),
        )
    if name == "list_files":
        return client.list_files(args["agent_id"])
    if name == "read_file":
        return client.read_file(args["agent_id"], args["filename"])
    if name == "write_file":
        return client.write_file(args["agent_id"], args["filename"], args["code"])
    if name == "start_agent":
        return client.start(args["agent_id"])
    if name == "stop_agent":
        return client.stop(args["agent_id"])
    if name == "agent_status":
        return client.status(args["agent_id"])
    if name == "agent_logs":
        return client.logs(args["agent_id"], tail=args.get("tail", 100))
    if name == "agent_records":
        return client.records(args["agent_id"], limit=args.get("limit", 50))
    raise ValueError(f"unknown tool {name}")


def serve():
    client = Client()
    out = sys.stdout

    def send(msg):
        out.write(json.dumps(msg) + "\n")
        out.flush()

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            continue
        rid = req.get("id")
        method = req.get("method")

        if method == "initialize":
            send({"jsonrpc": "2.0", "id": rid, "result": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "dispatcher", "version": "0.5.0"},
            }})
        elif method == "tools/list":
            send({"jsonrpc": "2.0", "id": rid, "result": {"tools": TOOLS}})
        elif method == "tools/call":
            params = req.get("params") or {}
            try:
                result = call_tool(client, params.get("name"), params.get("arguments") or {})
                text = result if isinstance(result, str) else json.dumps(result, indent=2)
                send({"jsonrpc": "2.0", "id": rid, "result": {
                    "content": [{"type": "text", "text": text}],
                }})
            except (ApiError, ValueError, KeyError, OSError) as e:
                send({"jsonrpc": "2.0", "id": rid, "result": {
                    "content": [{"type": "text", "text": f"error: {e}"}],
                    "isError": True,
                }})
        elif method == "ping":
            send({"jsonrpc": "2.0", "id": rid, "result": {}})
        elif rid is not None:
            send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": f"method not found: {method}"}})
