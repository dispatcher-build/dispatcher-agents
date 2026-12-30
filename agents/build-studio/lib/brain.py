import base64
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from .net import open_url

LABELS = {"codex": "Codex", "claude": "Claude Code", "key": "Claude"}


def quiet():
    return {"creationflags": 0x08000000} if os.name == "nt" else {}


def tool_env():
    allowed = {
        "HOME",
        "USER",
        "PATH",
        "APPDATA",
        "LOCALAPPDATA",
        "USERPROFILE",
        "SYSTEMROOT",
        "TEMP",
        "TMP",
        "LANG",
        "LC_ALL",
        "XDG_CONFIG_HOME",
        "XDG_RUNTIME_DIR",
        "CODEX_HOME",
        "PATHEXT",
        "COMSPEC",
        "SystemRoot",
    }
    env = {k: v for k, v in os.environ.items() if k in allowed}
    home = Path.home()
    extra = [
        home / ".local" / "bin",
        home / ".claude" / "local",
        Path("/opt/homebrew/bin"),
        Path("/usr/local/bin"),
        Path("/usr/lib/chatgpt/resources"),
    ]
    if os.environ.get("APPDATA"):
        extra.append(Path(os.environ["APPDATA"]) / "npm")
    env["PATH"] = os.pathsep.join([str(p) for p in extra] + [env.get("PATH", "")])
    return env


def provider():
    env = tool_env()
    found = {name: shutil.which(name, path=env["PATH"]) for name in ("codex", "claude")}
    wanted = os.environ.get("SPEECH_AI", "none").strip().lower()
    if wanted in ("none", "off"):
        return "", None
    order = [wanted] if wanted in LABELS else []
    for name in order:
        if name == "key" and os.environ.get("ANTHROPIC_API_KEY"):
            return "key", None
        if found.get(name):
            return name, found[name]
    return "", None


def label():
    return LABELS.get(provider()[0], "")


def ask(prompt, image=None, timeout=420):
    name, binary = provider()
    if not name:
        raise FileNotFoundError("no assistant")
    if name == "key":
        return ask_key(prompt, image, timeout)
    env = tool_env()
    with tempfile.TemporaryDirectory() as tmp:
        if image:
            shutil.copyfile(image, Path(tmp) / "frames.jpg")
        if name == "codex":
            args = [
                binary,
                "exec",
                "--ignore-user-config",
                "--ephemeral",
                "--skip-git-repo-check",
                "--sandbox",
                "read-only",
                "-o",
                "answer.txt",
            ]
            if image:
                args.extend(["-i", "frames.jpg"])
            subprocess.run(
                args + ["-"],
                input=prompt,
                text=True,
                encoding="utf-8",
                capture_output=True,
                env=env,
                cwd=tmp,
                check=True,
                timeout=timeout,
                **quiet(),
            )
            return (Path(tmp) / "answer.txt").read_text(encoding="utf-8").strip()
        args = [
            binary,
            "-p",
            "--strict-mcp-config",
            "--output-format",
            "text",
            "--tools",
            "Read" if image else "",
        ]
        if image:
            args.extend(["--allowedTools", "Read"])
            prompt = (
                "First read the image file frames.jpg in the current folder. It holds the still frames described below.\n"
                + prompt
            )
        done = subprocess.run(
            args,
            input=prompt,
            text=True,
            encoding="utf-8",
            capture_output=True,
            env=env,
            cwd=tmp,
            check=True,
            timeout=timeout,
            **quiet(),
        )
        return done.stdout.strip()


def ask_key(prompt, image, timeout):
    content = []
    if image:
        data = base64.b64encode(Path(image).read_bytes()).decode()
        content.append(
            {
                "type": "image",
                "source": {"type": "base64", "media_type": "image/jpeg", "data": data},
            }
        )
    content.append({"type": "text", "text": prompt})
    body = json.dumps(
        {
            "model": os.environ.get("SPEECH_MODEL", "claude-sonnet-5-6"),
            "max_tokens": 8000,
            "messages": [{"role": "user", "content": content}],
        }
    ).encode()
    headers = {
        "x-api-key": os.environ["ANTHROPIC_API_KEY"],
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    }
    with open_url(
        "https://api.anthropic.com/v1/messages",
        data=body,
        headers=headers,
        timeout=timeout,
    ) as response:
        reply = json.loads(response.read())
    return "".join(
        block.get("text", "")
        for block in reply.get("content", [])
        if block.get("type") == "text"
    ).strip()
