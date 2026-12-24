# Claude Dev

A Claude Code session with its own worktree, branch, port and window, for one task on one of your repositories, on your own computer with your own Claude login. Ask it to make a change, show a demo, take screenshots or open the pull request; it keeps that branch's app running on its own ports and shows it in its page. Start one per task to work on several at once.

[![Add to Dispatcher](https://dispatcher.build/add-to-dispatcher.svg)](https://dispatcher.build/install?agent=claude-dev)

## Before it works

Paste `DEV_REPO` into the agent's config.

## Run it locally

```bash
pip install ../../dispatchkit-sdk -r ../../requirements-agents.txt
LLM_DISABLED=1 python3 -u main.py
```
