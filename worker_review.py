"""Static review of an in-memory Dispatcher package. Standard library only."""
import ast
import hashlib
import json
import re
import warnings
from html.parser import HTMLParser

POLICY = 1
MAX_BYTES = 2 * 1024 * 1024
MAX_FILE = 1024 * 1024
MAX_FILES = 128
SLUG = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?")
LOGIN = re.compile(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,37}[a-zA-Z0-9])?")
RESERVED_AUTHORS = {"dispatcher", "dispatcher-build"}
RESERVED_ENV = {"AGENT_ID", "USER_ID", "AUTOMATION_MODE", "HOME", "PATH", "AGENT_RUN_MODE", "AGENT_MAX_RUNTIME_MIN"}
RESERVED_PREFIXES = ("PYTHON", "LD_", "AWS_", "DISPATCHKIT_", "ECS_", "AGENT_DATA_DIR", "PIP_")
PATH = re.compile(r"(?:[A-Za-z0-9_][A-Za-z0-9._-]*/)*[A-Za-z0-9_][A-Za-z0-9._-]*")
EXCLUDE = {"data", "logs", "uploads", "outputs", "__pycache__", "node_modules", "venv", "credentials", "secrets"}
SOURCE = (".py", ".md", ".txt", ".json", ".html", ".js", ".css", ".toml", ".ts", ".jsx", ".tsx", ".yaml", ".yml", ".csv")
SECRET_KEY = re.compile(r"(?<!MAX_)(?<!NUM_)(KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL|WEBHOOK_URL|WEBHOOK)S?$", re.I)
SENSITIVE = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|\b(?:gh[pousr]_|github_pat_|sk-(?:proj-)?|AKIA|xox[baprs]-)[a-zA-Z0-9_-]{12,}"
    r"|(?:api[_-]?key|access[_-]?token|secret|password|authorization|bearer)[\"']?\s*[:=]\s*[\"'][^\"'\s]{10,}"
    r"|\bhttps?://[^\s/:@]{1,128}:[^\s/@]{1,256}@", re.I,
)
IMPACT = {
    "package": "Anyone downloading the public files, including reviewers and future installers.",
    "runtime": "Each installed copy can run Python with that worker’s files and configured access.",
    "credentials": "Credentials supplied by the installer and the connected account.",
    "notifications": "If enabled, notifications can reach configured email or webhook recipients.",
    "network": "External services can receive requests, identifiers and any data the code includes.",
    "writes": "Recipients or shared remote accounts may see messages or changed data.",
    "storage": "The installer’s uploads, records and stored results.",
    "links": "Linked workers and the people or services that consume their outputs.",
    "cost": "The installer may incur hosted runtime or model charges on repeated runs.",
    "ui": "Anyone opening the worker view and any data the view can read through the bridge.",
    "platform": "Hosted compute, runtime dependencies and the service account available to the worker.",
    "credit": "The credited builder, other entrants and the public leaderboard.",
    "setup": "New installers may be unable to reproduce the first result.",
}
LEVELS = ("note", "review", "high", "block")


def fingerprint(slug, files):
    entries = [(p, hashlib.sha256(b).hexdigest()) for p, b in sorted(files.items())]
    return hashlib.sha256(json.dumps([POLICY, slug, entries], separators=(",", ":")).encode()).hexdigest()


def safe_path(path):
    return len(path) <= 200 and PATH.fullmatch(path) and not SENSITIVE.search(path)


def _unique(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError
    return result


def _invalid(_):
    raise ValueError


def read_manifest(raw):
    obj = json.loads(raw.decode("utf8"), object_pairs_hook=_unique, parse_constant=_invalid)
    if not isinstance(obj, dict):
        raise ValueError
    serialized = json.dumps(obj, ensure_ascii=False, allow_nan=False)
    if "\\u0000" in serialized:
        raise ValueError
    serialized.encode()
    return obj


class Report:
    def __init__(self, slug, files):
        self.slug = slug
        self.digest = fingerprint(slug, files)
        self.logic = hashlib.sha256(json.dumps(sorted(
            hashlib.sha256(raw).hexdigest() for path, raw in files.items()
            if path.endswith((".py", ".js", ".html")) and raw.strip()
        )).encode()).hexdigest()
        self.issues = {}
        self.areas = {"runtime"}
        self.author = ""
        self.ui = "Default overview"

    def add(self, code, level, area, path, fix, line=1):
        self.areas.add(area)
        location = path if safe_path(path) else ""
        self.issues.setdefault((code, location), {
            "code": code, "level": level, "area": area, "path": location,
            "line": line or 1, "fix": fix,
        })

    def result(self):
        issues = sorted(self.issues.values(), key=lambda i: (-LEVELS.index(i["level"]), i["path"], i["line"]))
        level = issues[0]["level"] if issues else "note"
        return {
            "policy": POLICY, "slug": self.slug if SLUG.fullmatch(self.slug) and not SENSITIVE.search(self.slug) else "",
            "digest": self.digest, "logic": self.logic, "author": self.author, "ui": self.ui,
            "status": "blocked" if level == "block" else "pending",
            "risk": {"note": "low", "review": "medium", "high": "high", "block": "blocked"}[level],
            "impact": {key: IMPACT[key] for key in sorted(self.areas)},
            "issues": issues[:60], "more": max(0, len(issues) - 60),
        }


def invalid_report(slug, files, code, message):
    report = Report(slug, files)
    report.add(code, "block", "package", "", message)
    return report.result()


def _manifest(r, raw, community):
    def issue(code, level, area, fix):
        r.add(code, level, area, "agent.json", fix)

    try:
        m = read_manifest(raw)
    except (ValueError, RecursionError, OverflowError):
        issue("manifest", "block", "package", "Supply agent.json as a UTF-8 JSON object with unique keys and finite numbers.")
        return
    if not SLUG.fullmatch(r.slug) or m.get("id") != r.slug or SENSITIVE.search(r.slug):
        issue("identity", "block", "credit", "Use a lowercase, dashed folder name up to 40 characters and match the id.")
    author = m.get("author")
    if isinstance(author, str) and LOGIN.fullmatch(author) and author.lower() not in RESERVED_AUTHORS and not SENSITIVE.search(author):
        r.author = author
    elif community or author is not None:
        issue("author", "block", "credit", "Set author to the GitHub login opening this PR. Keep the existing author on an update.")
    if any(not isinstance(m.get(k), str) or not m[k].strip() for k in ("name", "goal")):
        issue("purpose", "block", "setup", "Give the worker a name and a goal describing input, task and useful result.")
    if m.get("runtime", "python") != "python" or m.get("entrypoint") != "main.py" or m.get("base_image", "dispatchkit-agent:latest") != "dispatchkit-agent:latest":
        issue("runtime", "block", "runtime", "Use the standard Python image with main.py as the entry point.")
    for k in ("schedule", "resources", "coordination", "ai_config", "env_vars"):
        if k in m and not isinstance(m[k], dict):
            issue("shape." + k, "block", "setup", f"Use an object for {k} or remove it.")
    for k in ("tags", "requires_env", "commands"):
        item_type = dict if k == "commands" else str
        if not isinstance(m.get(k, []), list) or not all(isinstance(v, item_type) for v in m.get(k, [])):
            issue("shape." + k, "block", "setup", f"Use a list of {item_type.__name__} values for {k}.")
    commands = m.get("commands")
    if isinstance(commands, list):
        for command in commands:
            if isinstance(command, dict) and (not isinstance(command.get("name"), str) or not command["name"].strip()
                                               or any(not isinstance(command.get(k, ""), str) for k in ("description", "template"))):
                issue("command", "block", "setup", "Give each command a text name. Use text for the description and template.")
    if not isinstance(m.get("category", ""), str) or m.get("kind", "agent") not in ("agent", "app"):
        issue("metadata", "block", "setup", "Use a text category and kind agent or app.")
    if any(k in m and not isinstance(m[k], bool) for k in ("ai_enabled", "chat_enabled")):
        issue("flags", "block", "setup", "Set ai_enabled and chat_enabled to true or false.")
    if isinstance(m.get("coordination"), dict) and m["coordination"].get("event_bus_url"):
        issue("coordination", "block", "network", "Remove coordination.event_bus_url. Use explicit worker links.")
    env = m.get("env_vars")
    env = env if isinstance(env, dict) else {}
    if isinstance(m.get("requires_env"), list) and any(not isinstance(k, str) or k not in env for k in m["requires_env"]):
        issue("setup", "block", "setup", "Declare each requires_env name in env_vars with a blank default.")
    if len(env) > 64 or any(len(str(value)) > 4096 for value in env.values() if isinstance(value, (str, bool, int, float))):
        issue("settings-size", "block", "setup", "Keep at most 64 settings with up to 4096 characters each. Use uploads for larger inputs.")
    for key, value in env.items():
        name = key.upper()
        required = isinstance(m.get("requires_env"), list) and key in m["requires_env"]
        ignored_cloud_key = name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY") and value == "" and not required
        if ignored_cloud_key:
            issue("ignored-key", "high", "platform", "Dispatcher removes these reserved cloud settings. Use a user-configured integration with limited access.")
            continue
        if (not re.fullmatch(r"[a-zA-Z_][a-zA-Z_0-9]*", key) or name in RESERVED_ENV
                or name.startswith(RESERVED_PREFIXES) and name != "AWS_REGION"):
            issue("reserved-env", "block", "runtime", "Remove platform, Python and installer environment overrides.")
        if not isinstance(value, (str, bool, int, float)) and value is not None:
            issue("env-type", "block", "setup", "Use simple env_vars values. Use an empty string for missing settings.")
        if SECRET_KEY.search(name):
            if value not in ("", None):
                issue("secret-default", "block", "credentials", "Remove credential defaults, rotate exposed values and use empty strings.")
            elif required:
                issue("required-key", "high", "credentials", "List required permissions, setup and revocation. Return needs_setup until access is configured.")
            elif name in ("NOTIFY_WEBHOOK_URL", "SMTP_PASSWORD"):
                issue("notifications", "review", "notifications", "Explain what optional notifications include and verify the configured recipients.")
            else:
                issue("credentials", "high", "credentials", "Declare any required credential in requires_env. Explain scopes, destination and revocation.")
        if isinstance(value, str) and "@" in value and "." in value.split("@", 1)[1]:
            issue("personal-default", "block", "package", "Remove personal addresses from defaults.")
    schedule = m.get("schedule")
    if isinstance(schedule, dict):
        mode = schedule.get("mode")
        if mode not in ("always_on", "interval", "local", "on_demand") or (m.get("kind") == "app" and mode != "on_demand"):
            issue("schedule-mode", "block", "cost", "Choose on_demand, interval, local or always_on. Apps can only use on_demand.")
        for field, low, high in (("every_minutes", 1, 10080), ("at_minute", 0, 1439)):
            value = schedule.get(field)
            if value is not None and (type(value) is not int or not low <= value <= high):
                issue("schedule." + field, "block", "cost", f"Use a whole number between {low} and {high} for {field}.")
    if not isinstance(schedule, dict) or schedule.get("mode") != "on_demand":
        issue("schedule", "review", "cost", "Prefer on_demand. Document frequency, stop controls and maximum cost for recurring work.")
    if m.get("ai_enabled", True):
        issue("ai", "review", "cost", "Set ai_enabled to false when unused. Document model inputs and usage limits.")
    tick = m.get("tick_interval", 60)
    if type(tick) not in (int, float) or tick <= 0:
        issue("interval", "block", "cost", "Choose a positive numeric tick_interval.")
    elif tick < 5:
        issue("interval", "high", "cost", "Avoid rapid polling. Explain the run limit and backoff.")
    resources = m.get("resources")
    if isinstance(resources, dict):
        for key, default in (("cpu_limit", 0.25), ("memory_limit_mb", 512)):
            num = resources.get(key, default)
            valid = (type(num) in (int, float) and 0 < num <= 4 if key == "cpu_limit"
                     else type(num) is int and 128 <= num <= 30720)
            if not valid:
                issue("resources", "block", "cost", "Use up to 4 positive CPU units and 128–30720 MiB of memory in whole numbers.")
            elif num > default:
                issue("capacity", "review", "cost", "Document the larger compute tier or choose the default size.")


def _name(node):
    names = []
    while isinstance(node, ast.Attribute):
        names.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        names.append(node.id)
    return ".".join(reversed(names))


def _python(r, path, source):
    def flag(node, code, level, area, fix):
        r.add(code, level, area, path, fix, node.lineno)

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            tree = ast.parse(source, filename=path)
    except (SyntaxError, ValueError, RecursionError) as e:
        r.add("syntax", "block", "runtime", path, "Fix the Python syntax or split a deeply nested expression.", getattr(e, "lineno", 1))
        return

    def has_body(method):
        return any(not (isinstance(stmt, ast.Pass) or
                        (isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant)))
                   for stmt in method.body)

    aliases = {}
    sdk = False
    implemented = False
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for item in node.names:
                mod = (node.module or "") + "." + item.name if isinstance(node, ast.ImportFrom) else item.name
                aliases[item.asname or item.name.split(".")[0]] = mod if item.asname or isinstance(node, ast.ImportFrom) else mod.split(".")[0]
                root = mod.split(".")[0]
                if root in {"requests", "httpx", "aiohttp", "urllib", "socket", "smtplib", "ftplib", "boto3", "http", "websockets", "selenium", "yfinance"}:
                    flag(node, "external", "review", "network", "List destinations, data sent, timeouts and any redirects. Restrict user-supplied URLs.")
                if root in {"subprocess", "ctypes", "multiprocessing", "importlib", "pickle", "marshal"}:
                    flag(node, "process", "high", "runtime", "Justify native, process or dynamic loading access. Never execute user input.")
                if root in {"anthropic", "openai", "boto3"}:
                    flag(node, "provider", "review", "credentials", "List the provider, data shared and required account permissions.")
        if path == "main.py" and isinstance(node, ast.Constant) and node.value == "did one unit of work (cycle ":
            flag(node, "starter", "block", "setup", "Replace the starter’s demonstration result with a real result. Test it with two different inputs.")
        if isinstance(node, ast.ClassDef):
            if any(_name(b).split(".")[-1] == "Agent" or aliases.get(_name(b)) == "dispatchkit.Agent" for b in node.bases):
                sdk = True
                implemented |= any(isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and has_body(n) for n in node.body)
        if isinstance(node, ast.While) and isinstance(node.test, ast.Constant) and node.test.value is True:
            flag(node, "loop", "review", "cost", "Let the SDK schedule work. Bound retries and idle time.")
        if not isinstance(node, ast.Call):
            continue
        name = _name(node.func)
        first, sep, rest = name.partition(".")
        name = aliases.get(first, first) + sep + rest
        fn = name.split(".")[-1]
        if name in {"eval", "exec", "builtins.eval", "builtins.exec", "os.system", "os.popen", "pickle.load", "pickle.loads", "marshal.loads"} or (
            name.startswith("subprocess.") and any(k.arg == "shell" and not (isinstance(k.value, ast.Constant) and k.value.value is False) for k in node.keywords)
        ):
            flag(node, "execution", "block", "runtime", "Remove dynamic execution, shell evaluation and executable deserialization. Use structured data and explicit APIs.")
        if name in {"self.publish", "self.input_path", "self.output_path"}:
            flag(node, "links", "review", "links", "Check linked inputs and exported fields. Keep private records out of shared outputs.")
        elif fn in {"post", "put", "patch", "delete", "send", "sendmail", "send_message", "publish", "upload_file", "send_email"}:
            flag(node, "side-effect", "high", "writes", "Identify recipients and write scopes. Require confirmation and guard against duplicate sends or writes.")
        if fn in {"read_upload", "read_text", "read_bytes", "write_text", "write_bytes", "open", "record", "query", "output", "upload"}:
            flag(node, "files", "note", "storage", "Describe retention, redaction and which outputs are shared.")
        if fn in {"unlink", "rmtree", "rename"} or name in {"os.remove", "os.replace"}:
            flag(node, "destructive", "high", "storage", "Check target paths and explain how users recover lost or overwritten files.")
        if fn in {"fetch", "fetch_json", "urlopen", "request", "webhook"}:
            flag(node, "external", "review", "network", "List destinations, data sent, timeouts and any redirects. Restrict user-supplied URLs.")
        if fn in {"ask_llm", "ask_llm_json", "invoke_model", "converse"}:
            flag(node, "model", "review", "cost", "Limit model calls, disclose what leaves the worker and test with models disabled.")
    if path == "main.py" and not sdk:
        r.add("sdk", "block", "runtime", path, "Subclass dispatchkit.Agent in main.py so the SDK owns startup, chat and scheduling.")
    elif path == "main.py" and not implemented:
        r.add("empty-worker", "block", "setup", path, "Replace the empty starter with a useful phase or command and show its first result.")


class _UI(HTMLParser):
    def __init__(self, report, path):
        super().__init__()
        self.r = report
        self.path = path

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag in {"iframe", "object", "embed", "base"} or tag == "script" and "src" in values or tag == "link" and "href" in values:
            self.r.add("external-ui", "block", "ui", self.path, "Bundle scripts and styles into ui/index.html. Remove frames, remote resources and embedded objects.", self.getpos()[0])
        if any((v or "").strip().lower().startswith(("javascript:", "http:", "https:", "//")) for k, v in attrs if k in ("src", "action", "formaction", "poster")):
            self.r.add("remote-ui", "block", "network", self.path, "Remove remote loads and form submissions. Route data access through the worker.", self.getpos()[0])


def _review_text(r, path, source):
    match = SENSITIVE.search(source)
    if match:
        r.add("secret", "block", "credentials", path, "Possible credential. Remove it, rotate if exposed and check the commit history.", source.count("\n", 0, match.start()) + 1)
    if path.endswith(".py"):
        _python(r, path, source)
    if path == "requirements.txt":
        for line, value in enumerate(source.splitlines(), 1):
            dep = value.split("#", 1)[0].strip()
            if not dep:
                continue
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*(?:\[[a-zA-Z0-9_,.-]+\])?(?:(?:==|>=|<=|~=|!=|>|<)[0-9][A-Za-z0-9.*+-]*)?", dep):
                r.add("dependency-source", "block", "platform", path, "Use a named package from the standard index. Remove flags, links, paths and custom sources.", line)
            elif "==" not in dep or "*" in dep:
                r.add("floating", "high", "platform", path, "Remove dependencies already in the image. Pin and review any additional dependency and its transitive code.", line)
            else:
                r.add("dependency", "review", "platform", path, "Verify the package owner, release and transitive dependencies before any isolated boot.", line)
    if path.endswith(".html"):
        try:
            parser = _UI(r, path)
            parser.feed(source)
            parser.close()
        except (ValueError, AssertionError, RecursionError):
            r.add("markup", "block", "ui", path, "Fix malformed HTML before submitting.")
    if path.endswith((".html", ".js", ".jsx", ".ts", ".tsx", ".css")):
        for pattern, code, level, area, fix in (
            (r"\b(?:fetch|WebSocket|XMLHttpRequest|sendBeacon|EventSource)\s*\(|@import\b|url\(\s*['\"]?(?:https?:)?//", "ui-network", "high", "network", "Remove browser networking. Disclose remote calls made by the worker."),
            (r"\b(?:innerHTML|outerHTML)\s*=|insertAdjacentHTML\s*\(|dangerouslySetInnerHTML\s*[:=]", "markup-write", "high", "ui", "Use text nodes for untrusted results. Inspect any HTML rendering in the shipped bundle."),
            (r"\b(?:eval|Function)\s*\(", "ui-code", "block", "ui", "Bundle the UI locally. Remove string-to-code execution."),
            (r"\b(?:dispatcher|bridge)\s*\.\s*(?:run|command|upload|removeUpload)\s*\(", "ui-actions", "review", "ui", "Check that writes and paid runs happen only after a deliberate user action."),
        ):
            hit = re.search(pattern, source, re.I if code == "ui-network" else 0)
            if hit:
                if code == "markup-write" and path == "ui/index.html" and r.ui == "Preact bundle":
                    level = "review"
                    fix = "Check rendered HTML against the JSX source. Preact itself includes an HTML renderer. Inspect the shipped bundle too."
                r.add(code, level, area, path, fix, source.count("\n", 0, hit.start()) + 1)


def review_package(slug, files, *, community=True, changes_only=False):
    if len(files) > MAX_FILES or sum(map(len, files.values())) > MAX_BYTES or any(len(b) > MAX_FILE for b in files.values()):
        return invalid_report(slug, files, "size", "Keep at most 128 files, 1 MiB per file and 2 MiB total. Remove caches and generated data.")
    r = Report(slug, files)
    if not changes_only:
        _manifest(r, files.get("agent.json", b""), community)
    if not changes_only and "main.py" not in files:
        r.add("entry", "block", "runtime", "main.py", "Include main.py at the root of your worker.")
    if not changes_only and not files.get("README.md", b"").strip():
        r.add("example", "review", "setup", "README.md", "Give a sample input and expected result, access, cost and how to stop the worker.")
    if "ui/index.html" in files:
        if not files["ui/index.html"].strip():
            r.add("empty-view", "block", "ui", "ui/index.html", "Provide a working view or use the default overview.")
        r.ui = "Preact bundle" if "ui/worker.js" in files and b"preact" in files["ui/worker.js"].lower() else "Self-contained HTML"
        if r.ui == "Preact bundle":
            r.add("bundle", "note", "ui", "ui/worker.js", "Compare the self-contained page with the source in isolation. Keep local calculations in the browser.")
        r.areas.add("ui")
    elif not changes_only and "ui/worker.js" in files:
        r.add("build", "block", "ui", "ui/worker.js", "Run dispatcher ui build and include the generated ui/index.html.")
    names = set()
    for path, data in sorted(files.items()):
        if path == "lib/.gitkeep" and not data:
            continue
        if not safe_path(path) or not path.endswith(SOURCE) or EXCLUDE.intersection(path.split("/")) or path.lower() in names:
            r.add("fileset", "block", "package", path, "Keep only distinct source and documentation paths. Remove hidden files, runtime data, caches and binaries.")
            continue
        names.add(path.lower())
        try:
            source = data.decode("utf8")
        except UnicodeDecodeError:
            source = "\0"
        if "\0" in source or re.search(r"[\u202a-\u202e\u2066-\u2069]", source):
            r.add("encoding", "block", "package", path, "Use reviewable UTF-8 text without NUL or directional control characters.")
            continue
        _review_text(r, path, source)
    return r.result()


if __name__ == "__main__":
    import base64
    import sys

    if sys.platform == "linux":
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (256 * 1024 * 1024,) * 2)
        resource.setrlimit(resource.RLIMIT_CPU, (4, 4))
    worker, sources, changes = json.load(sys.stdin)
    decoded = {path: base64.b64decode(raw) for path, raw in sources.items()}
    print(json.dumps(review_package(worker, decoded, changes_only=changes)))
