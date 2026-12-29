## First run

What decision does this help with? Give a sample input, expected result and what changes when one input changes. Include setup and missing access behaviour.

## Access and blast radius

- What files, credentials, linked workers and accounts can it read or change?
- Which external services receive what data? What could reach other people?
- What triggers a run, how much can it cost, and how does someone stop or undo it?
- Why does it need any new dependency, model call or permission?

## Checks

- [ ] I ran `python3 validate_agents.py --review agents/<slug>`, fixed blockers and explained the other findings.
- [ ] I tested my own code on a clean install. It contains no personal data, tokens, private previews or generated state.
- [ ] A user can see what will happen before a paid run or an external action. The UI works on a narrow screen.
- [ ] This PR touches one worker. New workers credit my GitHub login. Updates keep the original author.
