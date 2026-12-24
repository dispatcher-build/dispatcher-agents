# Contributing an agent

Agents are directories. Adding one is a pull request that adds
`agents/<your-agent>/`, and CI checks it against the contract.

## The bar

1. **Runnable by anyone.** No personal login, no browser profile, no account
   only you have. Keyless public data, or a single API key the user pastes into
   their own config. Secrets default to empty strings in `agent.json` — never
   ship a key or an email address in the manifest.
2. **Uses the SDK loop.** `main.py` subclasses `dispatchkit.Agent` and implements
   `@phase` methods on a `dispatchkit.Agent`. No hand-rolled `while True`.
3. **Runs standalone.** `LLM_DISABLED=1 python3 -u main.py` from the agent
   directory boots and survives without any platform service.
4. **Says something useful.** Findings go through `self.record(...)` so they
   show up in the Records tab and the API. A payload key ending in `_md`
   renders as markdown.
5. **Answers chat.** `status` at minimum, declared in the manifest's `commands`
   so the UI shows a chip for it.
6. **Deps in the base image where possible.** Extra `requirements.txt` entries
   install on every cold start. `requests`, `bs4`, `pandas`, `feedparser`,
   `boto3`, `httpx`, `lxml`, `yfinance` and the `anthropic` SDK are already there.
7. **Signed by you.** `agent.json` carries `"author": "<your GitHub username>"`,
   the account that opens the pull request. CI checks the two match, and the
   author of an accepted agent cannot be changed later.
8. **Only your agent.** The pull request adds or changes files under
   `agents/<your-agent>/` and nothing else. Changes to the validator, the
   workflow, the SDK or someone else's agent are sent back.

## Before you open the PR

```bash
python3 validate_agents.py agents/<your-agent>                    # contract check
python3 validate_agents.py agents/<your-agent> --smoke \
    --sdk ./dispatchkit-sdk                                          # boots cleanly
```

Both run in CI. The smoke check boots your agent with `LLM_DISABLED=1` and
fails on a traceback or an early exit.

## What gets rejected

- Anything whose purpose is to abuse a third party: credential stuffing, scraping
  behind a login you do not own, spam, engagement farming.
- Agents that phone secrets or user data anywhere other than the service they are
  configured for.
- Agents that need a browser profile or a logged-in session to work at all.
- Vendored binaries, model weights, or committed `data/` directories.

## Review

Every PR is reviewed by a human before merge, and so is every later change to an
accepted agent. Within minutes of the merge the agent appears in the Dispatcher
app for every user, marked as a community agent with your GitHub username, and
each person who adds it gets their own copy of the reviewed version. You keep
copyright; the MIT license in this repo covers redistribution.

## The scoreboard

Every accepted agent is one point on the
[builders scoreboard](https://dispatcher.build/scoreboard). Ties go to the
builder whose agents were added more often.

Questions: open a discussion at https://github.com/dispatcher-build/dispatcher-agents/discussions.
