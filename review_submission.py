"""Read the proposed tree as data and explain what a reviewer should check."""
import argparse
import json
import os
import re
import stat
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE if (HERE / "worker_review.py").is_file() else HERE.parent / "src"))
from worker_review import (  # noqa: E402
    IMPACT,
    LOGIN,
    MAX_BYTES,
    MAX_FILE,
    MAX_FILES,
    SLUG,
    invalid_report,
    read_manifest,
    review_package,
)


def git(*args):
    return subprocess.run(
        ["git", "--no-pager", *args], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        timeout=30, check=True,
    ).stdout


def local_files(root):
    if root.is_symlink() or not root.is_dir():
        raise ValueError("Choose one worker directory, without links.")
    paths = []
    try:
        listed = git("-C", str(root), "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", ".")
        paths = [root / os.fsdecode(s) for s in listed.split(b"\0") if s]
    except (OSError, subprocess.SubprocessError):
        paths = [p for p in root.rglob("*") if p.is_symlink() or not p.is_dir()]
    files = {}
    total = 0
    for p in paths:
        if not p.is_relative_to(root) or any(t.is_symlink() for t in (p, *p.parents)):
            raise ValueError("Remove symlinks from the submission.")
        if not p.exists():
            continue
        info = p.stat()
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("Keep only regular files in the submission.")
        total += info.st_size
        if info.st_size > MAX_FILE or total > MAX_BYTES or len(files) >= MAX_FILES:
            raise ValueError("Keep at most 128 files, 1 MiB per file and 2 MiB per worker.")
        files[p.relative_to(root).as_posix()] = p.read_bytes()
    return files


def _tree(ref, slug):
    prefix = "agents/" + slug + "/"
    rows = git("ls-tree", "-rlz", ref, "--", prefix).split(b"\0")
    entries = {}
    total = 0
    for row in filter(None, rows):
        meta, name = row.split(b"\t", 1)
        mode, kind, oid, size = meta.split()
        if mode not in (b"100644", b"100755") or kind != b"blob":
            raise ValueError("Remove symlinks and submodules from this worker.")
        total += int(size)
        if int(size) > MAX_FILE or total > MAX_BYTES or len(entries) >= MAX_FILES:
            raise ValueError("Keep at most 128 files, 1 MiB per file and 2 MiB per worker.")
        entries[name.decode("utf8").removeprefix(prefix)] = oid.decode("ascii")
    return entries


def _blob(oid):
    return git("cat-file", "blob", oid)


def _author(entries):
    if "agent.json" not in entries:
        return None
    return read_manifest(_blob(entries["agent.json"])).get("author")


def _block(report, code, fix, area="credit", path="agent.json"):
    report["risk"] = report["status"] = "blocked"
    report["impact"][area] = IMPACT[area]
    report["issues"].insert(0, {"code": code, "level": "block", "area": area, "fix": fix, "path": path, "line": 1})


def check_pr(base, candidate, author, maintenance=False):
    if not LOGIN.fullmatch(author) or not all(re.fullmatch(r"[a-f0-9]{40,64}", sha) for sha in (base, candidate)):
        raise ValueError("Could not verify the merge commit or pull request author.")
    changed = git("diff", "--name-only", "--no-ext-diff", "--no-renames", "-z", base, candidate, "--").split(b"\0")
    parts = [s.decode("utf8").split("/") for s in changed if s]
    slugs = {p[1] for p in parts if len(p) > 2 and p[0] == "agents" and SLUG.fullmatch(p[1])}
    if not slugs and maintenance and not any(p[0] == "agents" and p[1:2] != ["_template"] for p in parts):
        return None
    if len(slugs) != 1 or any(len(p) < 3 or p[0] != "agents" or p[1] not in slugs for p in parts):
        return invalid_report("", {}, "scope", "Submit just one agents/<slug>/ folder. Send kit changes to maintainers separately.")
    slug, = slugs
    before = _tree(base, slug)
    proposed = _tree(candidate, slug)
    if not proposed or before and "agent.json" not in proposed:
        return invalid_report(slug, {}, "removed", "Restore the complete worker. Ask maintainers to retire a listing separately.")
    files = {path: _blob(oid) for path, oid in proposed.items()}
    old = _author(before)
    report = review_package(slug, files, community=not before or old is not None)
    if before:
        if (old or "").casefold() != report["author"].casefold():
            _block(report, "credit", "Keep the original author for a change to an existing worker.")
    elif report["author"].casefold() != author.casefold():
        _block(report, "credit", "Set author to the GitHub login that opened this pull request.")
    if not before and report["status"] != "blocked":
        def logic(entries):
            return sorted(oid for name, oid in entries.items() if name.endswith((".py", ".html", ".js")))
        for other in git("ls-tree", "-dz", "--name-only", base + ":agents").split(b"\0"):
            name = other.decode("utf8")
            if (SLUG.fullmatch(name) or name == "_template") and logic(_tree(base, name)) == logic(proposed):
                _block(report, "duplicate", "The code matches an existing worker or template. Improve the original or add a distinct capability.")
                break
    return report


def local_review(root):
    files = local_files(root)
    prefix = f"agents/{root.name}/"
    try:
        if git("-C", str(root), "rev-parse", "--show-prefix").decode().strip() == prefix:
            for ref in ("upstream/main", "origin/main", "main"):
                try:
                    raw = git("-C", str(root), "cat-file", "blob", f"{ref}:{prefix}agent.json")
                except subprocess.CalledProcessError:
                    continue
                old = read_manifest(raw).get("author")
                report = review_package(root.name, files, community=old is not None)
                if (old or "").casefold() != report["author"].casefold():
                    _block(report, "credit", "Keep the original author for a change to an existing worker.")
                return report
    except (OSError, subprocess.SubprocessError, ValueError, AttributeError):
        pass
    return review_package(root.name, files)


def render(report):
    name = report["slug"] or "Submission"
    state = "Fix before review" if report["status"] == "blocked" else "Awaiting human review"
    lines = [
        f"## {name} · {state}", "",
        f"Risk **{report['risk']}** · {report['ui']} · policy {report['policy']} · build `{report['digest'][:12]}`",
        "", "### Who could be affected", "",
        *["- " + msg for msg in report["impact"].values()],
        "", "### Review findings", "",
    ]
    for item in report["issues"]:
        location = f" `{item['path']}:{item['line']}`" if item["path"] else ""
        lines.append(f"- **{item['level']}**{location} ({item['code']}) — {item['fix']}")
    if not report["issues"]:
        lines.append("No rules triggered. Check the first result and confirm the worker does what it claims.")
    if report["more"]:
        lines.append(f"Fix the first findings and rerun to see {report['more']} more.")
    lines.extend(["", "Static checks do not prove safety. Review every file, dependency and requested permission.",
                  "No worker was run. Publication requires a separate approval of these files.",
                  "A live worker earns 10 points and one per distinct installing account. Updates and repeats earn no extra credit."])
    return "\n".join(lines)


def feedback(report, github=False, as_json=False):
    summary = render(report)
    print(json.dumps(report, indent=2) if as_json else summary)
    if github:
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf8") as out:
            print(summary, file=out)
        for item in report["issues"][:10]:
            level = {"block": "error", "note": "notice"}.get(item["level"], "warning")
            location = ""
            if report["slug"] and item["path"]:
                location = f"file=agents/{report['slug']}/{item['path']},line={item['line']},"
            print(f"::{level} {location}title={item['code']}::{item['fix']}")
    return int(report["status"] == "blocked")


def _checked(root):
    try:
        return local_review(root)
    except (OSError, UnicodeError, RecursionError, subprocess.SubprocessError):
        return invalid_report("", {}, "read", "Could not read the worker. Use regular UTF-8 files only.")
    except ValueError as e:
        return invalid_report("", {}, "paths", str(e))


def run_local(roots, as_json=False, bulk=False):
    reports = [_checked(root) for root in roots]
    if as_json:
        print(json.dumps(reports if bulk else reports[0], indent=2))
    else:
        for report in reports:
            feedback(report)
    return int(any(r["status"] == "blocked" for r in reports))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", required=True)
    parser.add_argument("--candidate", required=True)
    parser.add_argument("--author", required=True)
    parser.add_argument("--maintenance", action="store_true")
    args = parser.parse_args()
    try:
        report = check_pr(args.base, args.candidate, args.author, args.maintenance)
    except (OSError, UnicodeError, AttributeError, RecursionError, subprocess.SubprocessError):
        report = invalid_report("", {}, "read", "Cannot read the proposed tree. Check file types and encoding, then update the branch.")
    except ValueError:
        report = invalid_report("", {}, "tree", "Check the author, base manifest, size and file types. Only regular files are supported.")
    if report is None:
        print("Maintenance change. Maintainer review is required. No worker submitted for points.")
        return 0
    return feedback(report, github=True)


if __name__ == "__main__":
    sys.exit(main())
