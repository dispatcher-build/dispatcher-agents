# System Monitor

Keep watch over every worker on your account and over the computer it runs on, so the things you run never freeze it. Show which workers are not working as they should and let you start, stop or restart them; warn early when memory is filling up; let you close idle dev servers or quit the biggest programs. Runs on your own computer (Linux, Mac or Windows) and never stops anything by itself.

[![Add to Dispatcher](https://dispatcher.build/add-to-dispatcher.svg)](https://dispatcher.build/install?agent=system-monitor)

It works out of the box on its defaults.

## Run it locally

```bash
pip install ../../dispatchkit-sdk -r ../../requirements-agents.txt
LLM_DISABLED=1 python3 -u main.py
```
