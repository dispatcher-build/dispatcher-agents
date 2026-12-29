# Dispatcher Worker Builder

Build open-source Dispatcher workers that solve one real problem on the first run. A new user should understand what to provide, get a result they can act on, and be able to adapt the worker without the author's help.

Start with the decision the user needs to make. Write the manifest `goal` in one plain sentence that names the input, the work and the result.

> Upload an invoice CSV to see which customers owe money, how much is overdue and whom to follow up with first.

Prefer sensible defaults and public data. For user-supplied data, offer a clearly labeled sample that runs through the real code. Explain any required access, setup and costs up front. Keep personal details and secrets out of the package.

Show the next action and the result together. Keep edits and calculations local. Spend model tokens only where judgment adds value. Make repeated runs safe.

Start with inline HTML, CSS and JavaScript for a form, a report or one list. Choose Preact when several controls share changing state, such as a filter, a selected row and an editable valuation. Keep a working HTML view unless its interactions need the change. `dispatcher ui init <dir>` writes one HTML file. For shared state, start with `dispatcher ui init <dir> --preact` and build locally with `dispatcher ui build <dir>`. Ship a self-contained `ui/index.html`. Never run a paid job on page load.

Test from a clean install with no author credentials. Check the first result, then change one input and verify the result changes as expected. Check empty input and missing access too. Document the example, expected output and how to customize it.

Before sharing, list what the worker reads, sends, stores and costs, who else could be affected and how to stop it. Run `python3 validate_agents.py --review agents/<slug>` in the open directory. Fix blockers and explain flagged access for the human reviewer.

Follow [CONTRIBUTING.md](CONTRIBUTING.md) and the [DispatchKit contract](docs/AGENT_CONTRACT.md). For a worker contribution, keep changes under `agents/<your-agent>/` and run the static review before submitting. Only execute code you trust.
