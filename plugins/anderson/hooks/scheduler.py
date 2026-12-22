#!/usr/bin/env python3
"""
Gate notices. After each agent finishes, this hook reads the newest state.md and
emits hook JSON: the grill prompt after the plan, a HALT notice at a human gate.
It never chains implement -> diff_review: /anderson:approve-plan self-sequences
those (crew seats, effort twins, TRINITY on red), so a directive here would race it.
Drop the scheduler entries from hooks.json to drive every step by hand.
"""
import glob, json, os, re, sys

NEXT = {
    "plan":        ("grill",       "grill", None),
    "plan_review": ("plan_review", True,    None),
    "diff_review": ("diff_review", True,    None),
}
# 'grill' is deliberately NOT a key: once stage=grill the hook exits silently and
# never auto-advances past it, so the human interview can't be skipped. The
# grill -> plan_review transition is driven by /anderson:start once you're satisfied.

def field(t, k):
    m = re.search(
        rf"^\s*(?:[-*]\s+)?\**{re.escape(k)}\**\s*:\s*\**\s*(.*?)\s*\**\s*(?:#.*)?$",
        t, re.M)
    return m.group(1).strip() if m else None

def setf(t, k, v):
    return re.sub(rf"^(\s*(?:[-*]\s+)?\**{re.escape(k)}\**\s*:\s*\**).*?(\**\s*)$",
                  rf"\g<1>{v}\g<2>", t, flags=re.M)

def auto_rework(t):
    """The first `fix_first` goes straight to one rework round inside /anderson:approve-plan, so no
    gate notice may interrupt it, unless a finding is the human's call (`[owner]`)."""
    if "## Still open" not in t:
        return False
    still = t.split("## Still open", 1)[1].split("\n## ", 1)[0]
    return ((field(t, "diff_verdict") or "").startswith("fix_first") and field(t, "iteration") == "1"
            and "[owner]" not in still)

def emit(obj):
    print(json.dumps(obj))

def main():
    # Read stdin (re-entrancy guard must fire first, before any mutation or emit)
    try:
        data = json.load(sys.stdin)
    except Exception:
        data = {}

    if data.get("stop_hook_active") is True:
        sys.exit(0)

    hook_event = data.get("hook_event_name", "SubagentStop")

    states = sorted(glob.glob("feature-research/*/state.md"), key=os.path.getmtime)
    if not states: sys.exit(0)
    path = states[-1]; t = open(path).read()
    # auto-mode guard: if the most-recent state.md belongs to an auto run, the
    # orchestrator self-sequences all stages in one command turn — hook chaining
    # would conflict. Exit silently so gated runs (no mode: field) are untouched.
    if field(t, "mode") == "auto":
        sys.exit(0)
    stage, task = field(t, "stage"), field(t, "task")
    if stage in (None, "done") or stage not in NEXT: sys.exit(0)
    # A Stop fires when the main turn ends, even while the planner still runs in the background:
    # without plan.md there is nothing to grill yet, so the stage must not move (the band would
    # show "grill" over a live THE ARCHITECT).
    if stage == "plan" and not os.path.exists(os.path.join(os.path.dirname(path), "plan.md")): sys.exit(0)
    # state.md is repo content: a crafted task name would ride into the notice Claude acts on.
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", task or ""): sys.exit(0)
    if stage == "implement" and int(field(t, "iteration") or 0) > int(field(t, "max_iterations") or 2):
        notice = f"EXIT: {task} hit max_iterations. Escalating to you."
        emit({"hookSpecificOutput": {"hookEventName": hook_event, "additionalContext": notice}})
        sys.exit(0)
    # plan-review asked for another grill pass: route back, human-gated. The grill
    # step (no NEXT key) is the loop guard, so no counter/state field is needed.
    # Reset plan_verdict so the next plan_review starts clean and doesn't re-bounce.
    if stage == "plan_review" and field(t, "plan_verdict") == "regrill":
        t = setf(setf(t, "stage", "grill"), "plan_verdict", "pending")
        open(path, "w").write(setf(t, "gate", "human"))
        notice = (f"RE-GRILL ('{task}'): plan-review returned `regrill`. Back to the grill "
                  "step — interview the open decisions one at a time, fold answers into "
                  "plan.md, then advance to plan-review again. No subagent runs here.")
        emit({"hookSpecificOutput": {"hookEventName": hook_event, "additionalContext": notice}})
        sys.exit(0)
    # Approved in words: the band mod is about to start the fresh session, `gate: human` would undo it.
    if stage == "plan_review" and field(t, "gate") == "approved": sys.exit(0)
    if stage == "diff_review" and auto_rework(t): sys.exit(0)
    nxt, gate, directive = NEXT[stage]; t = setf(t, "stage", nxt)
    if gate == "grill":
        open(path, "w").write(setf(t, "gate", "human"))
        notice = (f"GRILL ('{task}'): plan drafted. Run the GRILL step of /anderson:start as "
                  "written there: route the tier first, triage the questions from plan.md, and "
                  "skip the conversation when none is 🔴 (a TRIVIAL plan asks only its LB rows "
                  "and `derived` criteria). No subagent runs here — this step is you.")
        emit({"hookSpecificOutput": {"hookEventName": hook_event, "additionalContext": notice}})
    elif gate:
        v = field(t, "diff_verdict" if nxt == "diff_review" else "plan_verdict")
        open(path, "w").write(setf(t, "gate", "human"))
        notice = f"HUMAN GATE ({nxt}) for '{task}', verdict={v}. Review feature-research/{task}/, then approve."
        emit({"hookSpecificOutput": {"hookEventName": hook_event, "additionalContext": notice}})
    else:
        open(path, "w").write(setf(t, "gate", "none"))
        emit({"decision": "block", "reason": f"{directive} task='{task}'."})

if __name__ == "__main__":
    main()
