---
name: statusline
description: Turn the quota-statusline status line on or off in the user's Claude Code settings.
argument-hint: on | off
disable-model-invocation: true
---
Run `python3 "${CLAUDE_PLUGIN_ROOT}/plugin_setup.py" <on or off>` (use `python` when there is no `python3`). The argument given was: "$ARGUMENTS"; with none, use `on`. Then tell the user in one line what it printed.
