---
description: "Quick-reference card: all anderson commands, arguments, gates, and tiers. One-shot display, reads nothing."
effort: low
---
Print the reference card below exactly as written — no tools, no state reads, no
additions, no commentary before or after. It is static help, not a dashboard
(that is `/anderson:status <slug>`).

```
ANDERSON — gated build loop: plan → grill → plan-review 🛑 → implement → [repair] → diff-review 🛑 → ship
                              [repair] fires only when tests are red

  /anderson:start <slug> <goal>                        begin gated task; halts at Gate 1 (plan)
  /anderson:approve-plan <slug>                        pass Gate 1 → clears the session, implement + diff-review, one automatic
                                                       rework round if needed; halts at Gate 2
  /anderson:rework <slug>                              fix blocking findings, checks sized by class:
                                                       edit (direct, no review) · proof (lean flow: tests
                                                       only, no review) · local (verify the delta) · deep (full)
  /anderson:approve-diff <slug>                        pass Gate 2 → commit, push, PR (guarded)
  /anderson:auto <id> <title> [body|@file]             no gates → draft PR (experimental)
  /anderson:status <slug>                              dashboard: stage, verdicts, next agent/model
  /anderson:proto <what> [--task <slug>]               2-3 throwaway variants (ASCII or HTML), you pick one
  /anderson:eval [ab|full|lean]                        is anderson getting better? A/B test, weekly trend, escaped bugs
  /anderson:demo                                       preview pipeline UX, no agents, no tokens
  /anderson:fleet                                      THE OPERATOR: launch card for the cross-repo session monitor
  /anderson:help                                       this card

  models:   planner opus/medium · implementer sonnet/medium · repair opus/high · reviews opus,
            fable/high where the tier escalates (see tier). No flags.

  crew:     bin/crew.py summons lens seats twice. Plan review: SERAPH (security) and NIOBE
            (performance) judge the design, THE ORACLE rules. Diff review: SERAPH, NIOBE and
            THE MEROVINGIAN (dead code) judge the code, AGENT SMITH rules. One lens agent,
            blind (agents/lens.md). The plan's Crew hint can add a seat, never drop one.

  runs:     python3 bin/runlog.py --summary — every finished run, tier, cost per tier (median tokens/time, rework rate) and crew hit rate
            (local log at ~/.claude/anderson/runs.jsonl, never sent anywhere).

  kind:     feat|fix|refactor|docs|chore, set by the planner. Same stages, different first step: a fix
            starts from its root cause and a test that fails today.

  repair:   tests red? the implementer gets ONE try, then TRINITY (test-fixer, ALWAYS opus/high,
            never tiered) root-causes it: reproduce, flake-check, name the cause, smallest
            fix, full suite green. It may never weaken, skip or delete a test. Verdicts: fixed ·
            flake · replan · needs-human; budget 2 rounds, then it escalates to you.

  tier:     trivial|normal|hard|critical, derived from the plan Scorecard, re-tiered on the
            real diff (escalates only). Sizes the reviews:
              trivial   plan-review opus/medium · no crew · no diff review (you read the diff)
              normal    plan-review opus/high   · diff-review opus/high
              hard      plan-review opus/high   · diff-review fable/high (auto: panel + fable arbiter);
                        opus/high when HARD only because sensitive at Risk 5-6 (LEAN HARD)
              critical  plan-review fable/high  · diff-review fable/high
            A goal that is one obvious edit runs QUICK: no planner, no review seat, straight to Gate 2.
            See docs/tiering.md.

  slices:   planner sizes the job (~tokens / 100k). 2+ slices → Gate 1 offers a split: slices
            stack on one branch, one draft PR (ready when the last ships), contracts between
            slices, slice 1 runs now. Plan review per slice; one diff review of the whole stack
            in the last slice. Each later slice re-grills only new questions; after each
            ship a ripple check flags contract changes, then offers the next slice (fresh session
            once ctx > 250k).
  slug:     a pasted branch name works (user/ar-123-title): dir = last segment, ship branch = the slug.
  state:    feature-research/<slug>/{state.md,plan.md,audit.md} — every command reads state.md,
            so a running flow also answers plain text: "approved, go" / "ship it" / "rework".
```
