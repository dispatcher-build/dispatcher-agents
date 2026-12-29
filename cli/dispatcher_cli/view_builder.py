import gzip
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

KIT = Path(__file__).with_name("view")


def compiler():
    digest = hashlib.sha256((KIT / "package-lock.json").read_bytes()).hexdigest()[:16]
    base = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "dispatcher"
    cache = base / ("view-" + digest)
    if not cache.is_dir():
        if not shutil.which("npm"):
            sys.exit("Install Node.js with npm to build a view. Running the worker needs neither.")
        base.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=base) as tmp:
            root = Path(tmp) / "build"
            root.mkdir()
            for name in ("package.json", "package-lock.json"):
                shutil.copyfile(KIT / name, root / name)
            subprocess.run(
                ["npm", "ci", "--prefer-offline", "--no-audit", "--no-fund", "--ignore-scripts"],
                cwd=root,
                check=True,
            )
            try:
                root.rename(cache)
            except OSError:
                if not cache.is_dir():
                    raise
    return cache


def build(folder):
    cache = compiler()
    bin_path = cache / "node_modules" / ".bin" / ("esbuild.cmd" if os.name == "nt" else "esbuild")

    def compile_text(text, *args):
        return subprocess.run(
            [str(bin_path), "--minify", "--target=es2020", *args],
            input=text,
            capture_output=True,
            cwd=cache,
            text=True,
            check=True,
        ).stdout.strip()

    source = (folder / "worker.js").read_text(encoding="utf-8")
    style = (folder / "worker.css").read_text(encoding="utf-8")
    hooks = (KIT / "bridge.js").read_text(encoding="utf-8")
    js = compile_text(
        hooks + "\n" + source,
        "--bundle",
        "--loader=jsx",
        "--jsx=automatic",
        "--jsx-import-source=preact",
        "--sourcefile=worker.js",
    )
    css = compile_text(style, "--loader=css")
    if "</script" in js.lower() or "</style" in css.lower():
        raise ValueError("Unsafe closing tag in the inline bundle")
    license_text = (cache / "node_modules/preact/LICENSE").read_text(encoding="utf-8").replace("--", "—")
    page = f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><meta name="dispatcher-page" content="full"><style>{css}</style></head><body><main id="root"></main><script>{js}</script><!--{license_text}--></body></html>\n'.encode()
    if len(page) > 512 * 1024:
        raise ValueError("View exceeds 512 KiB. Remove bundled data or libraries.")
    target = folder / "index.html"
    with tempfile.NamedTemporaryFile(dir=folder, delete=False) as tmp:
        tmp.write(page)
    Path(tmp.name).chmod(0o644)
    Path(tmp.name).replace(target)
    print(f"{target} · {len(page):,} bytes · {len(gzip.compress(page)):,} gzip", flush=True)


def preview(folder, records):
    data = json.loads(Path(records).read_text(encoding="utf-8")) if records else []
    if isinstance(data, dict):
        data = data.get("records", [data])
    if not isinstance(data, list) or not all(isinstance(item, dict) for item in data):
        raise ValueError("Expected a JSON array of records.")

    def literal(value):
        return json.dumps(value, ensure_ascii=True, separators=(",", ":")).replace("<", r"\u003c")

    stub = (KIT / "fixture.js").read_text(encoding="utf-8").replace("__RECORDS__", literal(data))
    css = (KIT / "preview.css").read_text(encoding="utf-8")
    page = (folder / "index.html").read_text(encoding="utf-8")
    csp = """<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; form-action 'none'; base-uri 'none'">"""
    head = re.search(r"<head\b[^>]*>", page, re.I)
    if not head:
        raise ValueError("Add a <head> to ui/index.html before previewing it.")
    source = page[:head.end()] + f"{csp}<style>{css}</style><script>{stub}</script>" + page[head.end():]
    target = folder.parent / ".worker-preview.html"
    if target.is_symlink():
        raise ValueError("Refusing to overwrite a link.")
    if target.exists() and "<title>Worker preview</title>" not in target.read_text(encoding="utf-8"):
        raise ValueError("Choose a directory without a conflicting .worker-preview.html file.")
    with tempfile.NamedTemporaryFile(dir=folder.parent, mode="w", encoding="utf-8", delete=False) as tmp:
        tmp.write(
            (KIT / "preview.html").read_text(encoding="utf-8").replace("__DOCUMENT__", literal(source))
        )
    Path(tmp.name).replace(target)
    print(target.resolve().as_uri())


def cmd_ui(args):
    folder = Path(args.dir) / "ui"
    names = ("worker.js", "worker.css")
    preact = getattr(args, "preact", False)
    if folder.is_symlink() or any((folder / f).is_symlink() for f in (*names, "index.html")):
        sys.exit("Use a regular ui directory and files, without links.")
    if preact and args.action != "init":
        sys.exit("--preact is only for init. Other commands detect the view from its files.")
    if args.records and args.action not in ("preview", "watch"):
        sys.exit("--records is only for preview or watch")
    if args.action == "init":
        folder.mkdir(parents=True, exist_ok=True)
        if any((folder / f).exists() for f in (*names, "index.html")):
            sys.exit("A worker view exists. Choose a new folder to try the starter.")
        if preact:
            for name in names:
                shutil.copyfile(KIT / name, folder / name)
        else:
            shutil.copyfile(KIT / "plain.html", folder / "index.html")
    plain = not any((folder / f).exists() for f in names)
    inputs = [folder / "index.html"] if plain else [folder / f for f in names]
    if not all(f.is_file() for f in inputs):
        sys.exit("Expected ui/index.html or both ui/worker.js and ui/worker.css. Start with dispatcher ui init.")
    if args.records:
        source = Path(args.records)
        if not source.is_file():
            sys.exit("Provide a readable JSON file for --records.")
        if source.resolve() in {
            (folder / "index.html").resolve(),
            (folder.parent / ".worker-preview.html").resolve(),
        }:
            sys.exit("Keep the JSON file separate from the generated view.")
        inputs.append(source)
    last = None
    while True:
        stamp = tuple(f.stat().st_mtime_ns if f.is_file() else None for f in inputs)
        if stamp != last:
            try:
                if plain:
                    page = inputs[0].read_bytes()
                    if not page.strip():
                        raise ValueError("ui/index.html is empty.")
                    print(f"{inputs[0]} · {len(page):,} bytes · {len(gzip.compress(page)):,} gzip")
                else:
                    build(folder)
                if args.action in ("preview", "watch"):
                    preview(folder, args.records)
            except (subprocess.CalledProcessError, ValueError, OSError) as e:
                message = (getattr(e, "stderr", None) or str(e)).split("node:child_process:")[0].strip()
                offset = len((KIT / "bridge.js").read_text(encoding="utf-8").splitlines()) + 1

                def fix_line(m):
                    n = int(m[2])
                    return m[1] + str(n - offset) + m[3] if n > offset else m[0]

                print(re.sub(r"(?m)^(\s*(?:worker\.js:)?)(\d+)(:| \|)", fix_line, message), file=sys.stderr)
                if args.action != "watch":
                    sys.exit(1)
            last = stamp
        if args.action != "watch":
            return
        time.sleep(0.35)
