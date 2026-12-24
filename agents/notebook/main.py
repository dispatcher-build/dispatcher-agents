import asyncio
import hashlib
import json
import os
import uuid
from datetime import date

from dispatchkit import Agent, llm, phase

TYPES = {"h", "todo", "bullet", "text"}
MAX_NOTEBOOK_CHARS = 18000

SYSTEM = """You edit a personal notebook for its owner. The notebook is tabs, each a page of blocks.
Block types: h (heading), todo (task, may have done and a due date YYYY-MM-DD), bullet, text.
Reply with one JSON object and nothing else: {"reply": "<one short sentence saying what you did, or the answer to a question>", "ops": [...]}
Ops, applied in order:
{"op": "add", "tab": "<tab name, made if it does not exist>", "after": "<block id, optional, default end of tab>", "blocks": [{"type": "todo", "text": "...", "due": "YYYY-MM-DD", "done": false}]}
{"op": "edit", "id": "<block id>", "text": "...", "type": "...", "due": "YYYY-MM-DD or empty to clear", "done": true}
{"op": "delete", "id": "<block id>"}
{"op": "rename_tab", "tab": "<tab name>", "name": "<new name>"}
{"op": "delete_tab", "tab": "<tab name>"}
Change only what was asked. Group related new items under a heading. Use tasks for things to do or reach, bullets for facts. Plain text, no markdown, no emojis. If nothing should change, use an empty ops list and answer in reply."""


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def clean_block(raw: dict) -> dict:
    kind = raw.get("type") if raw.get("type") in TYPES else "text"
    block = {"id": new_id(), "type": kind, "text": str(raw.get("text") or "").strip()}
    if kind == "todo":
        block["done"] = bool(raw.get("done"))
        if raw.get("due"):
            block["due"] = str(raw["due"])[:10]
    return block


def find_tab(tabs: list, name) -> dict | None:
    wanted = str(name or "").strip().lower()
    return next((t for t in tabs if str(t.get("name") or "").strip().lower() == wanted), None)


def find_block(tabs: list, block_id) -> tuple:
    for tab in tabs:
        for index, block in enumerate(tab.get("blocks") or []):
            if block.get("id") == block_id:
                return tab, index
    return None, -1


def apply_ops(tabs: list, ops: list) -> int:
    changed = 0
    for op in ops:
        if not isinstance(op, dict):
            continue
        kind = op.get("op")
        if kind == "add":
            blocks = [clean_block(b) for b in op.get("blocks") or [] if isinstance(b, dict)]
            if not blocks:
                continue
            tab = find_tab(tabs, op.get("tab"))
            if tab is None:
                tab = {"id": new_id(), "name": str(op.get("tab") or "New tab").strip()[:40], "blocks": []}
                tabs.append(tab)
            existing = tab.setdefault("blocks", [])
            if len(existing) == 1 and not (existing[0].get("text") or "").strip():
                existing.clear()
            _, index = find_block([tab], op.get("after"))
            at = index + 1 if index >= 0 else len(existing)
            existing[at:at] = blocks
        elif kind == "edit":
            tab, index = find_block(tabs, op.get("id"))
            if tab is None:
                continue
            block = tab["blocks"][index]
            if "text" in op:
                block["text"] = str(op["text"] or "").strip()
            if op.get("type") in TYPES:
                block["type"] = op["type"]
            if block["type"] == "todo":
                block["done"] = bool(op.get("done", block.get("done")))
                if "due" in op:
                    block.pop("due", None)
                    if op["due"]:
                        block["due"] = str(op["due"])[:10]
            else:
                block.pop("done", None)
                block.pop("due", None)
        elif kind == "delete":
            tab, index = find_block(tabs, op.get("id"))
            if tab is None:
                continue
            del tab["blocks"][index]
            if not tab["blocks"]:
                tab["blocks"].append(clean_block({}))
        elif kind == "rename_tab":
            tab = find_tab(tabs, op.get("tab"))
            name = str(op.get("name") or "").strip()[:40]
            if tab is None or not name:
                continue
            tab["name"] = name
        elif kind == "delete_tab":
            tab = find_tab(tabs, op.get("tab"))
            if tab is None or len(tabs) < 2:
                continue
            tabs.remove(tab)
        else:
            continue
        changed += 1
    return changed


def outline(tabs: list) -> str:
    lines = []
    for tab in tabs:
        lines.append(f"TAB {tab.get('name') or 'Untitled'}")
        for b in tab.get("blocks") or []:
            extra = ""
            if b.get("type") == "todo":
                extra = (" [done]" if b.get("done") else " [open]") + (f" [due {b['due']}]" if b.get("due") else "")
            lines.append(f"  {b.get('id')} {b.get('type')}{extra}: {b.get('text') or ''}")
    return "\n".join(lines)


class Notebook(Agent):
    @property
    def path(self):
        return self.config.data_dir / "uploads" / "notebook.json"

    def saved(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def tabs(self) -> list:
        return [t for t in self.saved().get("tabs") or [] if isinstance(t, dict)]

    def write(self, tabs: list) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            self.path.with_name("notebook.prev.json").write_bytes(self.path.read_bytes())
        draft = self.path.with_name("notebook.json.tmp")
        draft.write_text(json.dumps({"tabs": tabs}), encoding="utf-8")
        os.replace(draft, self.path)

    async def edit(self, text: str) -> dict:
        saved = self.saved()
        tabs = [t for t in saved.get("tabs") or [] if isinstance(t, dict)]
        if not tabs and any(saved.get(k) for k in ("todos", "goals", "notes")):
            return {"text": "Open the notebook page once so it can update to tabs, then ask again.", "changed": False}
        page = outline(tabs)
        if len(page) > MAX_NOTEBOOK_CHARS:
            return {"text": "This notebook is too long for me to edit from chat yet.", "changed": False}
        prompt = f"Today is {date.today().isoformat()}.\n\nRequest: {text}\n\nNotebook now:\n{page or '(empty)'}"
        answer = await self.ask_json(prompt, system=SYSTEM, max_tokens=8000)
        reply = str(answer.get("reply") or "").strip()
        ops = answer.get("ops") if isinstance(answer.get("ops"), list) else []
        changed = apply_ops(tabs, ops)
        if changed:
            self.write(tabs)
        if not reply:
            reply = "Done." if changed else "I could not work out a change from that. Try saying it another way."
        return {"text": reply, "changed": bool(changed)}

    def summary(self, tabs: list) -> tuple:
        today = date.today().isoformat()
        lines, count, late = [], 0, 0
        for tab in tabs:
            tasks = [b for b in tab.get("blocks") or []
                     if b.get("type") == "todo" and not b.get("done") and (b.get("text") or "").strip()]
            if not tasks:
                continue
            tasks.sort(key=lambda b: b.get("due") or "9999")
            lines.append(f"**{tab.get('name') or 'Untitled'}**")
            for b in tasks:
                due = b.get("due") or ""
                overdue = bool(due) and due < today
                late += overdue
                when = f" (overdue, {due})" if overdue else " (due today)" if due == today else f" (due {due})" if due else ""
                lines.append(f"- {b['text'].strip()}{when}")
            lines.append("")
            count += len(tasks)
        title = f"{count} task{'' if count == 1 else 's'} open" + (f", {late} overdue" if late else "")
        if not lines:
            lines = ["No open tasks." if tabs else "Nothing here yet. Open the worker's page and start writing."]
        return title, "\n".join(lines).strip()

    @phase()
    async def snapshot(self):
        tabs = self.tabs()
        title, body = self.summary(tabs)
        digest = hashlib.sha256(json.dumps([tabs, title, body], sort_keys=True).encode()).hexdigest()
        if self.state.get("digest") == digest:
            return
        self.record("snapshot", {"summary_md": body}, title=title)
        self.state["digest"] = digest

    async def on_command(self, cmd):
        text = (cmd.get("text") or "").strip()
        if text.lower() != "list" and text and llm.enabled():
            return await self.edit(text)
        title, body = self.summary(self.tabs())
        return f"{title}\n\n{body}"


if __name__ == "__main__":
    asyncio.run(Notebook().run())
