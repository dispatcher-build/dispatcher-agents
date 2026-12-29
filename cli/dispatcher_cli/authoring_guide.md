# Building a Dispatcher worker over MCP

Read this once per session before writing worker code. It is the same contract the
in-app assistant follows.

## Before anything: know your target

Call `get_target`. `https://dispatcher.build` is production: `start_agent` there bills
real agent-minutes and the worker is visible to the account owner. A `localhost` URL is
a development instance. Say which one you are on before creating or starting anything.

## The loop

1. `list_bases`, then `create_agent` (name, goal, `base_id`). It starts from the blank
   template: a skeleton `main.py` that does nothing useful. Never leave it in place.
2. `write_file` the complete `main.py`, any `lib/*.py`, `requirements.txt`, `README.md`
   (rendered as Instructions on the Overview) and `ui/index.html` when the worker
   takes input or files from the user. Whole files, never partial.
3. `update_agent_manifest` with a one-sentence `goal`, the chat `commands` the worker
   handles, a `tick_interval` (15 for interface-driven workers) and `tags`.
4. `set_agent_env` for config and keys. A worker that needs a key the user has not
   supplied must call `self.needs_setup("VAR", hint)` rather than idling.
5. `set_agent_schedule`: `interval` for periodic jobs (loosest cadence that fits),
   `on_demand` for an input-output worker the user triggers from its interface (it
   runs once per use and costs nothing in between), `always_on` only when it must
   react within seconds around the clock.
6. Test: `upload_file` fixtures if it takes files, `start_agent`, `send_command`,
   then `agent_logs`, `agent_records`, `agent_chat`, `list_outputs` and
   `download_output` to check the real result. Fix and `restart_agent` (with
   `recreate: true` after a `requirements.txt` change). `stop_agent` when done.
7. Report the worker id, what it does, what the user must supply, and what was verified.

## Code contract

- Subclass `dispatchkit.Agent`; never write your own loop. `from dispatchkit import Agent, phase`.
- Work is `@phase(every_hours=H | every_minutes=M | when=lambda a: ...)` async methods.
  The first due phase runs each tick and the SDK stamps `state["last_<name>"]`.
- `self.state` is a persisted dict; call `self.save_state()` after changing it outside a phase.
- Output is `self.record(kind, payload, title=..., tags=[...], dedupe_key=...)`. Records are
  what the Overview shows. Put readable text in a payload key ending `_md`, or in `text`/`summary`.
- `self.alert(title, payload, level="info"|"error")` badges the worker on the canvas. Use sparingly.
- Chat: `async def on_command(self, command)` returns a str or dict; fall back to
  `await super().on_command(command)`. `command["text"]` is the message.
- LLM: `await self.ask_llm(prompt, system=..., stub=...)` and `await self.ask_json(...)`
  are text-only and budgeted (`LLM_MAX_CALLS_PER_DAY`, `LLM_DISABLED=1` returns the stub).
  For PDFs or images call Bedrock directly with `anthropic.AnthropicBedrock` content blocks
  (`{"type": "document", "source": {"type": "base64", "media_type": "application/pdf", ...}}`)
  and keep the guardrails: check `dispatchkit.llm.enabled()`, call `llm._check_budget(data_dir)`
  before and `llm._record_call` / `llm._log_usage` after.
- HTTP: `await self.fetch(url, ...)` (retries, public-host guard). Storage: `self.store` (SQLite).
- Base image has `requests`, `bs4`, `pandas`, `anthropic[bedrock]`, `httpx`, `lxml`, `feedparser`,
  `yfinance`. Anything else goes in `requirements.txt`; prefer pure-Python packages (the image is Alpine).
- No explanatory comments in code. Config comes from `os.environ`.

## Files in and out

- The user uploads through the interface into `data/uploads/` (pdf, csv, tsv, txt, json, xlsx,
  xls, docx, png, jpg; 32 MB each, 32 files). Read `Path(self.config.data_dir, "uploads")`.
- Hand files back with `self.publish(name, bytes)`; they land in `data/out/` and are
  downloadable. Fingerprint processed inputs in `self.state` so a wake does not redo them.
- Emit a `progress` record per step and one result record when done, so the interface can poll.

## Interface contract (`ui/index.html`)

One self-contained page, inline CSS and JS, no external scripts or fonts. It is the whole
Overview tab: the app draws only its header bar (name, status, Start/Stop, tabs) above it,
and nothing else of the worker is shown, so a page that wants a history list or a
chat box draws it itself from `records()` and `command()`. Keep it to what
the user acts on. `window.dispatcher` is
injected, every call returns a Promise and rejects with the server's message:

`command(text)`, `run(text?)`, `records({kind, limit})`, `chat({limit})`, `query(sql)`, `status()`,
`uploads()`, `upload(file, name?)`, `readUpload(name)`, `removeUpload(name)`, `outputs()`, `download(name)`,
`dictate({lang?})` (resolves `{text}` when the speaker stops; the app's page runs the browser's
speech recognition because the sandboxed frame cannot use the microphone), `dictateStop()`,
`onDictation(cb)` (`cb(text, final)` with the running transcript), `preview(url)` (shows an
app running on the user's own computer, a `localhost` address only, in a panel above the
page; `preview('')` hides it), `ready()` (see below).

The sandbox has no `localStorage`. A page keeps its own state by uploading JSON
(`upload(new Blob([json]), 'inputs.json')`) and reading it back with `readUpload`; the worker
reads the same file from `data/uploads/`. Lists and tables come from `query(sql)` against the
worker's SQLite store, which the platform can read even while the worker is stopped.

Call `dispatcher.ready?.()` once the page has drawn its real data (after the first
`records`/`readUpload` answers): the app keeps the page hidden until then, so the user
never sees an empty first render. A page that never calls it is shown as soon as it loads.

By default the page sits in a centred 960px column with the app's padding around it.
`<meta name="dispatcher-page" content="full">` in `<head>` hands it the whole tab
instead: no column, no padding, full width, and at least the tab's height, so the page
sets its own width and margins. Either way the frame grows to the page's content height
and the tab scrolls as one document: no outer scrollbar inside the page. Drop zones must be
block-level (`label { display:block }`), every user-supplied string is HTML-escaped,
and errors are translated into plain language for a non-technical user.

Render current state on load (uploads, outputs, latest result), poll every few seconds
while a run is in flight and show errors inline. Drive the primary action with
`dispatcher.run('command text')`: it queues the command and starts one run, so the user
never starts the worker by hand. A run-once worker drains its inbox before its tick, so
the command reaches `on_command`, and the container exits when the job is done. Look: the app injects its theme into the frame as CSS variables on `<html>`,
switching live between light and dark: `--bg`, `--panel`, `--inset`, `--border`, `--border-strong`,
`--text`, `--dim`, `--faint`, `--link`, `--ok`, `--warn`, `--err`, plus a base `body` style
(system-ui 14px, page background, page text). Use those variables for every neutral colour and
never hardcode a grey, black or white; pick one accent colour of your own. Choose the smallest layout that fits the work. For a single action,
try one form and its result. For comparison or repeated decisions, include the
context, filters and earlier results people need. Design a useful empty state,
clear type hierarchy, narrow screens and keyboard focus. No duplicate app
title, decorative cards or generic dashboard. Use real copy without emojis.
Keep sorting, filtering, previews and recalculation in the browser. Never start
a worker on page load.

Start with inline HTML, CSS and JavaScript for a form, a report or one list. Choose Preact when several controls share changing state, such as a filter, a selected row and an editable valuation. Keep a working HTML view unless its interactions need the change.

`dispatcher ui init <dir>` starts a plain HTML page with no build dependencies.
For stateful pages use `dispatcher ui init <dir> --preact`, then
`dispatcher ui watch <dir>` or `dispatcher ui build <dir>`. Edit
`ui/worker.js` (JSX with Preact hooks) and `ui/worker.css`. The build inlines
the runtime into `ui/index.html`. Upload all three files. Never send bare JSX
as HTML. Simple views can stay plain HTML with inline CSS and JS. Test both
themes and a phone width. Use `dispatcher ui preview <dir> --records sample.json`
for a private offline check with saved records. Leave off `--records` to test
empty states. No browser-side compiler, CDN or extra server.

Keep one main action visible at a time. For multi-step tasks, show the inputs
for the current step and let users revisit earlier steps without losing work.
Let the Overview scroll long content. Keep secondary settings in a disclosure.
Dispatcher supplies basic form and keyboard focus styles in a low-priority CSS
layer. Use `data-stack` for a spaced column, `data-actions` for a wrapping row,
`data-primary` on the main button and `data-hint` for supporting text. These are
optional. The worker's own unlayered CSS takes precedence.

## Definition of done

The worker produced a real result from real input on this instance, you read that result
(record, log line, downloaded file), and you told the user exactly what was and was not verified.
