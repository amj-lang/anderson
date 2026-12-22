---
description: "Loop the implementer on the checker's blocking findings, then diff-review and halt."
argument-hint: <task-slug>
effort: medium
---
Task slug = "$ARGUMENTS". Blocking findings are already in state.md "Still open", each tagged
`fix: edit|local|deep` by the reviewer that raised it (`fix: proof` too in a `flow: lean` run).

REWORK CLASS: a rework round costs only the checks its findings need. Pick the class BEFORE any
edit; it only ever goes up, never down.
- Round class = the highest tag in "Still open" (edit < proof < local < deep). An untagged finding counts
  as `local`. A security finding (raised or confirmed by SERAPH) is never below `local`.
  A RECURRING finding (tagged ` · recurs`: the last review ruled it still open after a fix) makes
  the round `deep`: a fix that did not hold needs a fresh full read. A second round without one
  stays at its tags.
- DEEP CAP: `deep` runs only at tier HARD or CRITICAL. Below HARD a `deep` round runs as `local`
  with no size limit (NORMAL's first review was one opus/high seat; a full re-read buys little).
  Target: `deep` in at most 25% of rework rounds (`runlog.py --summary` flags it).
- Snapshot first: `rework_base:` in the state.md STATE block = `git stash create` output, or
  `git rev-parse HEAD` when that prints nothing (a clean tree). It changes nothing on disk.
  `git diff <rework_base>` is then this round's delta; a file the round creates is untracked, so
  add the new paths from `git status --short` and read them whole.
- After the fix, MEASURE the delta (`git diff --stat <rework_base>` + new files) and raise the
  class when it outgrew its tag: an `edit` round that changed anything but prose (docs,
  comments, strings shown to people) → `local`; over 200 changed lines, or a file no finding
  named → `deep` (then the DEEP CAP). Test files count toward neither: a fix that adds its test
  is expected. A raised class runs its own checks on top of what already ran.
- Append `- rework_class: <class>` (the final one) under `## Done so far`.

Then, by class:
- EDIT: no subagent. Set iteration += 1 (approve-plan's max_iterations exit applies). Apply each finding's fix yourself, exactly as the
  finding states it, in the files it names. Run the repo's lint (and typecheck when a touched
  file is code). Measure the delta. Still `edit` → move the fixed items from "Still open" to
  `## Done so far`, set `diff_verdict: ship (edit round, unreviewed)`, `gate: human`, and print
  the GATE 2 card below. No tests, no crew, no AGENT SMITH.
- PROOF (`flow: lean` only): the code is right, its proof isn't. iteration += 1 (max_iterations applies),
  `stage: implement`, `gate: none`.
  Invoke the **implementer** on "Still open", told "PROOF ROUND: change tests and Evidence cells only;
  show each new or repaired test failing with the change it proves reverted, then passing". Run the full
  suite (tee to `evidence/tests.log`; red → TRINITY). Measure the delta: a product file changed →
  `local`. Else set `stage: diff_review`, `diff_verdict: ship (proof round, unreviewed)`, `gate: human`, print the GATE 2 card
  below with `rework proof · <n> proofs repaired · suite green`. No crew, no AGENT SMITH.
- LOCAL: run `${CLAUDE_PLUGIN_ROOT}/commands/approve-plan.md` top to bottom (iteration, re-tier,
  TIER LINE, implement, TRINITY on red, then step 2) with step 2 replaced by a VERIFY ROUND, unless
  the delta measures `deep`:
  crew = only the lenses that raised a finding in "Still open" (their PERSONA, same agent as their
  last seat); scope = the delta. Then AGENT SMITH on the tier's agent, told: "VERIFY ROUND for
  task <task>: rework_base <sha>. Review ONLY `git diff <rework_base>` plus the new files
  <list>. For each 'Still open' item, rule closed or still open with one line why; tag a still
  open item ` · recurs`. Block on a new bug inside the delta; do not re-review code outside it." The full-review rules (criteria,
  evidence, typecheck) apply only to the criteria rows a finding names.
- DEEP: run `${CLAUDE_PLUGIN_ROOT}/commands/approve-plan.md` top to bottom, as written
  (iteration += 1 and the max_iterations exit, re-tier, TIER LINE, implement, TRINITY on red,
  crew + full diff review, GATE 2 card, halt).

In every class the implementer fixes ONLY "Still open", and a round that leaves the tests RED
goes to TRINITY (approve-plan's step 1b), never back to the implementer.

GATE 2 card for an EDIT or PROOF round:
```
🔴 GATE 2 · AWAITING YOU
  rework edit · <n> findings fixed directly · lint <clean | n/a> · no review ran
  → read the delta (`! git diff <rework_base>`), then
  /anderson:approve-diff <task> to ship, or /anderson:rework <task>.
```
LOCAL and DEEP print approve-plan's GATE 2 card, with `rework <class>` added to its tier line.
