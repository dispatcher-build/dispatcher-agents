## What this agent does

<!-- One or two sentences. What does it watch, and what does it tell the user? -->

## Checklist

- [ ] `python3 validate_agents.py agents/<name>` passes
- [ ] `agent.json` has `"author"` set to my GitHub username
- [ ] This pull request only touches `agents/<name>/`
- [ ] `python3 validate_agents.py agents/<name> --smoke --sdk ./dispatchkit-sdk` passes
- [ ] Runs with no credentials of mine — any key the user needs is an empty env default
- [ ] No `data/`, no vendored binaries, no committed secrets
- [ ] `status` works in chat and is declared in `agent.json` commands

## Anything a reviewer should know

<!-- Rate limits, third-party terms of service, why it is worth running. -->
