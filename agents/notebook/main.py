import asyncio
import hashlib
import json
from datetime import date

from dispatchkit import Agent, phase


class Notebook(Agent):
    def tabs(self) -> list:
        path = self.config.data_dir / "uploads" / "notebook.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        tabs = data.get("tabs") if isinstance(data, dict) else None
        return [t for t in tabs or [] if isinstance(t, dict)]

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
        title, body = self.summary(self.tabs())
        return f"{title}\n\n{body}"


if __name__ == "__main__":
    asyncio.run(Notebook().run())
