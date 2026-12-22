---
description: "Is anderson getting better? A/B test of the flow, weekly trend, escaped bugs. A card here, charts in a local page. `ab` starts the test, `full` / `lean` pin a flow."
argument-hint: "[ab | full | lean]"
allowed-tools: Bash(python3:*)
effort: low
---
!`python3 "${CLAUDE_PLUGIN_ROOT}/bin/evals.py" $ARGUMENTS --open 2>&1`

Print the output above exactly as it is, in a code fence. One line of output (a flow was set) → stop
there. Otherwise add at most two lines: the one number that
moved most between the last two weeks, and what it could be confounded with (few runs, bigger tasks).
When the A/B status is ADOPT, KEEP or STOP, end by asking me whether to run the command it names.
Never switch the flow without my answer.
