# Dispatcher Workers

**What did you have to check twice today?**

A competitor changed a price. A release shipped. A service went down. Put a worker on your [Dispatcher map](https://dispatcher.build) to watch for the next change and tell you what happened.

[Join Discord](https://discord.gg/FsNfs4AEYY) · [Browse the source](agents/) · [Share an idea](https://github.com/dispatcher-build/dispatcher-workers/discussions) · [Meet the builders](https://dispatcher.build/leaderboard)

## Give a worker its first job

Choose a job below. The install page shows the worker’s access and schedule. Add your own copy, configure it and start it when you’re ready.

| I want to know… | Try it on my map | Read the code |
| --- | --- | --- |
| Did that pricing page change? | [Website Change Monitor](https://dispatcher.build/install?agent=site-monitor) | [Source](agents/site-monitor) |
| Did a competitor lower their price? | [Competitor Price Watch](https://dispatcher.build/install?agent=competitor-price-watch) | [Source](agents/competitor-price-watch) |
| Is the outage on our vendor’s side? | [Vendor Status Watch](https://dispatcher.build/install?agent=vendor-status-watch) | [Source](agents/vendor-status-watch) |
| Did a project we use ship a release? | [GitHub Repo Radar](https://dispatcher.build/install?agent=github-repo-radar) | [Source](agents/github-repo-radar) |
| Where are people talking about us? | [Brand Mention Monitor](https://dispatcher.build/install?agent=brand-mention-monitor) | [Source](agents/brand-mention-monitor) |

Want to see how a worker earns its place? Give Website Change Monitor a public changelog you already follow. When it reports a change, compare the result with the page. **What did it catch? What did it miss?** Bring that example to [Discord](https://discord.gg/FsNfs4AEYY).

Hosted runs can incur charges. Check the worker’s requirements before connecting an account. Your copy stays yours when the original changes.

## Bring a problem to the community

You can help without writing code. Start with something you did this week. A concrete example gives the next builder a way to test their work.

> Every Friday I check six supplier pages. I only care when a delivery date slips. Can a worker show me the old date, the new date and a link to the source?

[Talk it through on Discord](https://discord.gg/FsNfs4AEYY) or [start a public discussion](https://github.com/dispatcher-build/dispatcher-workers/discussions). If something broke, [open an issue](https://github.com/dispatcher-build/dispatcher-workers/issues/new) with the worker name, what you tried and what you expected. Use sample data. Leave out credentials, customer details and private recordings.

## Build the next worker

Find a worker in [the library](agents/) that gets close. Improve it, or fork this repository and start from the template in your clone.

```bash
cp -R agents/_template agents/my-worker
```

Set the ID to `my-worker` and the author to your GitHub login in `agent.json`. Give the worker one useful job. Include a sample input, the result a new user should expect and what happens if access is missing.

```bash
python3 validate_agents.py --review agents/my-worker
```

[Submit one worker per pull request](CONTRIBUTING.md). A reviewer checks the exact build before it can appear on the map. [Track your submission](https://dispatcher.build/submissions) and share a short demo in Discord so someone else can try it.

The [builder leaderboard](https://dispatcher.build/leaderboard) credits the original author with 10 points for a live worker and 1 more for each distinct account that installs it.

[Worker contract](docs/AGENT_CONTRACT.md) · [Python SDK](dispatchkit-sdk/) · [Command line tools](cli/) · [MIT license](LICENSE)
