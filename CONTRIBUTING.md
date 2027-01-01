# Submit a Dispatcher worker

A useful worker solves one real problem on a clean install. Read the [builder brief](AGENTS.md) and [SDK contract](docs/AGENT_CONTRACT.md).

## Build and check

1. Copy `agents/_template/` into `agents/<slug>/`. Match `agent.json` id to the folder. Set the author to your GitHub login. Updates keep the original author, even when someone else contributes a fix.
2. Use `dispatchkit.Agent` in `main.py`. Record useful results and explain any setup. Use public inputs or a labeled sample, empty credential defaults and the smallest permissions. Keep a single form in HTML. Use bundled Preact for linked controls.
3. Include a README with a sample input, expected output, external services, required access, costs, possible side effects and recovery steps. Keep the PR inside that worker folder.
4. Check your submission from the root of your fork before pushing it.

```bash
python3 validate_agents.py --review agents/my-worker
python3 validate_agents.py --review agents/my-worker --json
python3 validate_agents.py --review --root agents --json
```

The check reads source files without installing packages or running your worker. It shows the location, risk, people or data affected and a fix. A **block** must be fixed. Explain **high** and **review** findings in the PR. A **note** is guidance. Check the full diff for secrets, including git history. Immediately rotate an exposed credential.

Test your own code on a fresh install. Change one input and verify the result changes. Check empty input, missing access and repeated runs. Never boot an unfamiliar submission or install its requirements on your workstation. The `--smoke` and `--live` flags execute code. Disabling an LLM does not isolate a worker.

## Review and feedback

Open a pull request to main. Read **Checks → Agent contract** for the report. CI reads the merge tree with the base branch checker and verifies authorship. It never needs a token, a model or your credentials. Keep a submission under 128 regular files, 1 MiB per file and 2 MiB total. Do not include symlinks, runtime state, keys, credentials, user data, vendored binaries, remote UI scripts or private previews.

Maintainers review usefulness, quality and security. Spam, abuse, deceptive side effects and duplicate listings do not qualify. A merge puts the exact build in the Dispatcher review queue. Check [submission status](https://dispatcher.build/submissions) with the folder name. If changes are requested, address the feedback and submit the update. A new build needs fresh approval. Static checks alone cannot prove a worker is safe.

A [live worker](https://dispatcher.build/leaderboard) earns its original builder **10 points** plus **1 per distinct signed-in account that installs it**. Opening PRs, approval alone, revisions and repeat installs add no points. Hidden or withdrawn workers do not count. Users get their own copy of an approved release. Existing copies do not update automatically.

You retain copyright. The repository MIT license covers redistribution. See [discussions](https://github.com/dispatcher-build/dispatcher-workers/discussions) for help.
