# Dev Lead

One board for every worktree of one of your repositories, on your own computer. It shows where each branch stands and its pull request, warns when two worktrees are changing the same files, says which pull request to land first and what to sync after, and lists finished worktrees you can remove. It reads git and GitHub only and never edits a branch.

[![Add to Dispatcher](https://dispatcher.build/add-to-dispatcher.svg)](https://dispatcher.build/install?agent=dev-lead)

## Before it works

Paste `DEV_REPO` into the agent's config.

## Run it locally

```bash
pip install ../../dispatchkit-sdk -r ../../requirements-agents.txt
LLM_DISABLED=1 python3 -u main.py
```
