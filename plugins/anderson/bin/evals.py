#!/usr/bin/env python3
"""Is anderson getting better? A/B tests the flow on real runs and reports what happened after the merge.

usage: evals.py report [--open] [--no-fetch]   terminal card + <dir>/evals.html
       evals.py ab | full | lean               alternate flows, or pin one (default: full, no experiment)
       evals.py assign <task-dir>              choose this task's flow, write it to state.md, print it
       evals.py hook                           SessionStart: weekly refresh in the background, one-line notice

Everything lives next to the run log (default ~/.claude/anderson). `gh` only reads your own PRs; nothing is
sent anywhere, and patches are kept as line hashes, never as source text.

A bug "escaped" when, within SOAK_DAYS of the merge, a PR titled fix/revert/hotfix replaced at least
MIN_LINES lines this run's PR had added (same file, same text). On the first 130 merged runs that was 15%;
"a later fix touched the same file" was 88%, which says nothing.
"""
import argparse
import hashlib
import html
import json
import math
import os
import random
import re
import subprocess
import sys
import time
import webbrowser
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import date, datetime
from statistics import mean, median

import runlog

DIR = os.path.dirname(runlog.LOG)
CONFIG, CACHE, ASSIGNED, PAGE = (os.path.join(DIR, n) for n in ("evals.json", "outcomes.json", "assignments.jsonl", "evals.html"))
SOAK_DAYS, MIN_LINES, WEEK = 7, 3, 7 * 86400

# One experiment at a time. A new one gets a new id: runs never mix between experiments.
# PER_ARM: the run-to-run spread (sd 0.56 of log tokens per planned k) lets 20 per arm see a ~40% saving.
EXP = {"id": "lean-review-1", "arms": ("full", "lean"), "tiers": ("normal", "hard"), "per_arm": 20, "max_per_arm": 30,
       "question": "Can we review less without shipping more bugs?"}


# ---------- files ----------

def load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def save(path, obj):
    os.makedirs(DIR, exist_ok=True)
    tmp = f"{path}.{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f)
    os.replace(tmp, path)


def lines_of(path):
    out = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    pass
    except OSError:
        pass
    return [d for d in out if isinstance(d, dict)]


def all_runs():
    return runlog.latest([r for r in lines_of(runlog.LOG) if isinstance(r.get("state"), dict) and r.get("outcome")
                          and re.match(r"\d{4}-\d\d-\d\dT", str(r.get("ts")))])


# ---------- the experiment ----------

def eligible(state):
    """Same review shape on both arms: gated, NORMAL or HARD, not a slice (a stack shares one diff review)."""
    return state.get("tier") in EXP["tiers"] and state.get("mode") != "auto" and "slice" not in state


def pick(tier):
    """The arm with fewer tasks in this tier so far; a coin on a tie. Keeps tiers balanced across arms."""
    n = Counter(a["flow"] for a in lines_of(ASSIGNED) if a.get("exp") == EXP["id"] and a.get("tier") == tier)
    low = min(n[a] for a in EXP["arms"])
    return random.choice([a for a in EXP["arms"] if n[a] == low])


def assign(task_dir):
    path = os.path.join(task_dir, "state.md")
    with open(path, encoding="utf-8") as f:
        text = f.read()
    state = runlog.state_of(text)
    if state.get("flow") in EXP["arms"]:
        return f"flow: {state['flow']} (already set)"
    state["tier"] = tier = state.get("tier", "").lower()
    if tier in ("", "pending"):
        return "flow not set: write the tier to state.md first, then run this again"
    mode = load(CONFIG, {}).get("flow", "full")
    test = mode == "ab" and eligible(state)
    flow = pick(tier) if test else "lean" if mode == "lean" and tier in EXP["tiers"] else "full"
    add = f"flow:            {flow}\n" + (f"experiment:      {EXP['id']}\n" if test else "")
    with open(path, "w", encoding="utf-8") as f:
        f.write(text.replace("<!-- STATE:END -->", add + "<!-- STATE:END -->", 1))
    if test:
        os.makedirs(DIR, exist_ok=True)
        with open(ASSIGNED, "a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "exp": EXP["id"], "task": state.get("task"), "tier": tier, "flow": flow}) + "\n")
    return f"flow: {flow}" + (f" · {progress()}" if test else "")


def in_test(runs):
    """Runs of this experiment. A task split at Gate 1 got its arm before the split: its diff review is deferred, so it is out."""
    return [r for r in runs if r["state"].get("experiment") == EXP["id"] and r["state"].get("flow") in EXP["arms"]
            and r["state"].get("tier") and "slice" not in r["state"]]


def progress():
    """`A/B lean-review-1 · full 7/20 · lean 6/20`, or '' when no experiment is on."""
    if load(CONFIG, {}).get("flow") != "ab":
        return ""
    n = Counter(r["state"]["flow"] for r in in_test(all_runs()) if r["outcome"] == "shipped")
    return f"A/B {EXP['id']} · " + " · ".join(f"{a} {n[a]}/{EXP['per_arm']}" for a in EXP["arms"])


def spend(r):
    """Billing-weighted tokens of the whole run, seats + main session, or None when either is missing."""
    main = (r.get("orchestrator") or {}).get("billed")
    return r["billed"] + main if r.get("billed") and main else None


def effect(runs, metric):
    """lean / full for a cost, per planned token, within tier: (ratio, lo, hi) with a 90% bootstrap interval, or None."""
    cells = defaultdict(list)
    sizes = [r["size_k"] for r in runs if r.get("size_k")]
    for r in runs:
        v = metric(r)
        if v:
            cells[r["state"]["tier"], r["state"]["flow"]].append(math.log(v / (r.get("size_k") or (median(sizes) if sizes else 1))))
    tiers = [t for t in EXP["tiers"] if all(len(cells[t, a]) >= 2 for a in EXP["arms"])]
    if not tiers:
        return None
    weight = {t: sum(len(cells[t, a]) for a in EXP["arms"]) for t in tiers}

    def gap(draw):
        return sum(weight[t] * (mean(draw(cells[t, "lean"])) - mean(draw(cells[t, "full"]))) for t in tiers) / sum(weight.values())
    rnd = random.Random(7)
    boot = sorted(gap(lambda v: rnd.choices(v, k=len(v))) for _ in range(2000))
    return tuple(math.exp(x) for x in (gap(lambda v: v), boot[100], boot[1899]))


def arm_stats(runs, seen):
    rs = [r for r in runs if r["outcome"] == "shipped"]
    outs = [seen[u] for u in map(pr_of, rs) if u in seen]
    soaked = [o for o in outs if o.get("escaped") is not None]
    first = [r["blocking"][0] for r in rs if r.get("blocking")]
    med = lambda v: median(v) if v else None
    return {"n": len(rs), "spend": med([s for s in map(spend, rs) if s]), "tokens": med([r["tokens"] for r in rs if r.get("tokens")]),
            "min": med([r["duration_ms"] / 6e4 for r in rs if r.get("duration_ms")]),
            "rework": sum(runlog.rework_rounds(r["state"]) > 0 for r in rs), "clean": (sum(b == 0 for b in first), len(first)),
            "escaped": sum(o["escaped"] for o in soaked), "soaked": len(soaked), "merged": sum(o.get("state") == "MERGED" for o in outs),
            "closed": sum(o.get("state") == "CLOSED" for o in outs), "aborted": len(runs) - len(rs)}


def by_arm(runs):
    return {a: [r for r in runs if r["state"]["flow"] == a] for a in EXP["arms"]}


def decide(runs, seen):
    """(status, sentence). The numbers propose; switching the default flow stays the person's call.
    The verdict is read twice, on the first per_arm runs and on the first max_per_arm: reading it at every
    report would call a winner twice as often when there is none (11% instead of 6%, simulated)."""
    test = sorted(in_test(runs), key=lambda r: r["ts"])
    shipped = by_arm([r for r in test if r["outcome"] == "shipped"])
    every = {a: arm_stats(v, seen) for a, v in by_arm(test).items()}
    low = min(map(len, shipped.values()))
    if every["lean"]["escaped"] - every["full"]["escaped"] >= 3:
        return "stop", f"lean let {every['lean']['escaped']} bugs through, full {every['full']['escaped']}. Go back: /anderson:eval full"
    if low < EXP["per_arm"]:
        return "running", "Too early to call: " + ", ".join(f"{a} {len(shipped[a])}/{EXP['per_arm']}" for a in EXP["arms"]) + " runs."
    look = EXP["max_per_arm"] if low >= EXP["max_per_arm"] else EXP["per_arm"]
    sample = {a: v[:look] for a, v in shipped.items()}
    s = {a: arm_stats(v, seen) for a, v in sample.items()}
    full, lean = s["full"], s["lean"]
    if any(x["soaked"] < .8 * (x["n"] - x["closed"]) for x in s.values()):
        known = ", ".join(f"{a} {s[a]['soaked']}/{s[a]['n']}" for a in EXP["arms"])
        return "soaking", f"Enough runs, not enough bug data yet: checked {known}. A run counts {SOAK_DAYS} days after its GitHub PR merges, and needs `gh`."
    e = effect(sample["full"] + sample["lean"], spend)
    if not e:
        return "running", "Enough runs, but too few carry a full cost. Needs the crew band (Claude Code mods)."
    r, lo, hi = e
    cost = f"lean costs {abs(1 - r) * 100:.0f}% {'less' if r < 1 else 'more'} (90% interval: {(1 - hi) * 100:.0f}% to {(1 - lo) * 100:.0f}% less)"
    bugs = f"escaped bugs {lean['escaped']}/{lean['soaked']} vs {full['escaped']}/{full['soaked']} on full"
    if lo > 1:
        return "keep", f"{cost}. Keep full: /anderson:eval full"
    if hi < 1 and lean["escaped"] > full["escaped"] + 1:
        return "keep", f"{cost}, but {bugs}. Not worth it: /anderson:eval full"
    if hi < 1 and every["lean"]["aborted"] > every["full"]["aborted"] + 1:
        return "keep", f"{cost}, but it aborts more ({every['lean']['aborted']} vs {every['full']['aborted']}). Not worth it: /anderson:eval full"
    if hi < 1:
        return "adopt", f"{cost}, {bugs} (no sign of more bugs, too few runs to prove it). Adopt it: /anderson:eval lean"
    if look < EXP["max_per_arm"]:
        return "extend", f"No clear winner at {look} per arm: {cost}. Next and last look at {EXP['max_per_arm']}."
    return "keep", f"No clear saving after {look} per arm: {cost}. Keep full: /anderson:eval full"


# ---------- what happened after the merge (gh, read only) ----------

PR = re.compile(r"https://github\.com/([\w.-]+/[\w.-]+)/pull/(\d+)")
FIX = re.compile(r"(fix|revert|hotfix)\b", re.I)
TEST = re.compile(r"(^|/)(tests?|__tests__|e2e|fixtures?|__snapshots__)/|\.(test|spec|stories)\.|(^|/)test_|_test\.", re.I)
SKIP = re.compile(r"\.(md|mdx|json|lock|snap|ya?ml|svg)$|(^|/)(dist|generated|vendor)/|\.generated\.", re.I)
UI = re.compile(r"\.(tsx|jsx|css|scss|vue|svelte)$|(^|/)(components|frontend)/")


def pr_of(r):
    m = PR.match(r.get("pr") or "")
    return m[0] if m else None


def gh(*args):
    try:
        p = subprocess.run(["gh", *args], capture_output=True, text=True, timeout=25)
        return p.stdout if p.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def epoch(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def view(url):
    d = json.loads(gh("pr", "view", url, "--json", "state,title,mergedAt,files") or "null")
    if not d:
        return None
    src = [f for f in d["files"] if not SKIP.search(f["path"]) and not TEST.search(f["path"])]
    ui = sum(bool(UI.search(f["path"])) for f in src)
    return {"state": d["state"], "title": d["title"], "merged": epoch(d["mergedAt"]) if d["mergedAt"] else None,
            "lines": sum(f["additions"] + f["deletions"] for f in src),
            "area": "docs/tests" if not src else "ui" if ui == len(src) else "ui+backend" if ui else "backend"}


def digest(patch, sign):
    """Hashes of the added (+) or removed (-) lines worth matching: 20+ characters, not an import or a comment."""
    keep = (x[1:].strip() for x in patch.splitlines() if x.startswith(sign) and not x.startswith(sign * 3))
    return sorted({hashlib.blake2b(s.encode(), digest_size=5).hexdigest() for s in keep
                   if len(s) >= 20 and not re.match(r"(import|from|//|#|\*|export \{)", s)})


def patch(url):
    m = PR.match(url)
    out = gh("api", "--paginate", f"repos/{m[1]}/pulls/{m[2]}/files?per_page=100", "--jq", ".[] | {f: .filename, p: .patch}")
    if out is None:
        return None
    rows = [json.loads(x) for x in out.splitlines()]
    rows = [d for d in rows if d["p"] and not SKIP.search(d["f"]) and not TEST.search(d["f"])]
    return {"add": {d["f"]: digest(d["p"], "+") for d in rows}, "rem": {d["f"]: digest(d["p"], "-") for d in rows}}


def merged_since(repo, day):
    out = gh("pr", "list", "-R", repo, "--state", "merged", "--limit", "1000", "--search", f"merged:>={day}", "--json", "url,title,mergedAt")
    if out is None or len(json.loads(out)) >= 1000:  # cut short: unknown, never "no bugs"
        return None
    return [{"url": p["url"], "merged": epoch(p["mergedAt"])} for p in json.loads(out) if FIX.match(p["title"])]


def gather(fn, items, until):
    """{item: fn(item)} for what finishes before `until`; the rest is picked up by the next report."""
    items = list(items)
    if not items or time.time() >= until:
        return {}
    ex = ThreadPoolExecutor(8)
    jobs = {ex.submit(fn, i): i for i in items}
    done, _ = wait(jobs, timeout=until - time.time())
    ex.shutdown(wait=False, cancel_futures=True)
    return {jobs[j]: j.result() for j in done if not j.exception() and j.result() is not None}


def escapes(url, out, fixes, patches):
    """1 when a fix replaced this PR's own lines in the window, 0 when none did, None when we can't tell yet."""
    near = [f["url"] for f in fixes if f["url"] != url and 0 < f["merged"] - out["merged"] <= SOAK_DAYS * 86400]
    if url not in patches or any(f not in patches for f in near):
        return None
    own = {f: set(h) for f, h in patches[url]["add"].items()}
    hit = any(sum(len(own.get(f, set()) & set(h)) for f, h in patches[u]["rem"].items()) >= MIN_LINES for u in near)
    return 1 if hit else 0 if time.time() - out["merged"] > SOAK_DAYS * 86400 else None


def outcomes(runs, seconds=50):
    """{pr url: {state, lines, area, escaped, …}}, cached; a merged PR is final once its window has closed."""
    cache = load(CACHE, {})
    prs, patches = cache.setdefault("prs", {}), cache.setdefault("patches", {})
    until = time.time() + seconds
    todo = {u for u in map(pr_of, runs) if u and not prs.get(u, {}).get("final")}
    prs.update({u: {**prs.get(u, {}), **o} for u, o in gather(view, todo, until).items()})
    merged = [u for u in todo if prs.get(u, {}).get("merged")]
    since = {}
    for u in merged:
        repo = PR.match(u)[1]
        since[repo] = min(since.get(repo, 9e18), prs[u]["merged"])
    fixes = gather(lambda repo: merged_since(repo, date.fromtimestamp(since[repo]).isoformat()), since, until)
    near = {f["url"] for u in merged for f in fixes.get(PR.match(u)[1], [])
            if 0 < f["merged"] - prs[u]["merged"] <= SOAK_DAYS * 86400}
    patches.update(gather(patch, (set(merged) | near) - set(patches), until))
    for u in merged:
        repo = PR.match(u)[1]
        if repo in fixes:
            prs[u]["escaped"] = escapes(u, prs[u], fixes[repo], patches)
            prs[u]["final"] = prs[u]["escaped"] is not None and time.time() - prs[u]["merged"] > SOAK_DAYS * 86400
    save(CACHE, cache)
    return prs


# ---------- report ----------

def week(r):
    y, w, _ = date.fromisoformat(r["ts"][:10]).isocalendar()
    return f"{y}-W{w:02d}"


def kind_of(r, seen):
    m = re.match(r"(feat|fix|refactor|docs|chore|test|perf|ci)\b", seen.get(pr_of(r), {}).get("title", ""))
    return r.get("kind") or (m[1] if m else "?")


def num(v, unit=""):
    if v is None:
        return "–"
    return (f"{v / 1e6:.1f}M" if v >= 1e6 else f"{v / 1e3:.0f}k" if v >= 1e4 else f"{v:.0f}") + unit


def part(a, b):
    return f"{a}/{b}" if b else "–"


def trend(runs, seen):
    g = defaultdict(list)
    for r in runs:
        g[week(r)].append(r)
    return [(w, arm_stats(g[w], seen)) for w in sorted(g)]


def card(runs, seen):
    status, says = decide(runs, seen)
    mode = load(CONFIG, {}).get("flow", "full")
    out = [f"anderson evals · {len(runs)} runs · flow: {'A/B test on' if mode == 'ab' else mode}", ""]
    if mode == "ab" or in_test(runs):
        out += [f"A/B {EXP['id']} · {EXP['question']}", f"  {status.upper()} · {says}",
                f"  {'flow':<6}{'runs':>6}{'spend':>8}{'min':>6}{'rework':>9}{'clean 1st':>11}{'escaped':>9}{'closed':>8}{'aborted':>9}"]
        for a, rs in by_arm(in_test(runs)).items():
            s = arm_stats(rs, seen)
            out.append(f"  {a:<6}{s['n']:>6}{num(s['spend']):>8}{num(s['min']):>6}{part(s['rework'], s['n']):>9}{part(*s['clean']):>11}{part(s['escaped'], s['soaked']):>9}{s['closed']:>8}{s['aborted']:>9}")
        out.append("")
    else:
        out += ["No A/B test on. Start one: /anderson:eval ab", ""]
    out.append(f"  {'week':<10}{'runs':>5}{'seat tok':>10}{'min':>6}{'rework':>9}{'clean 1st':>11}{'escaped':>9}{'closed':>8}")
    for w, s in trend(runs, seen)[-6:]:
        out.append(f"  {w:<10}{s['n']:>5}{num(s['tokens']):>10}{num(s['min']):>6}{part(s['rework'], s['n']):>9}{part(*s['clean']):>11}{part(s['escaped'], s['soaked']):>9}{s['closed']:>8}")
    left = sum(1 for u in map(pr_of, runs) if u and u not in seen)
    out += ["", f"escaped = a fix replaced {MIN_LINES}+ of the PR's own lines within {SOAK_DAYS} days of its merge"]
    if left:
        out.append(f"{left} PRs not looked up (no access, or out of time: run it again)")
    return "\n".join(out + [f"page: {PAGE}"])


E = html.escape
CSS = """
:root{color-scheme:light;--bg:#fff;--ink:#191919;--mute:#666;--line:#e6e6e6;--s1:#257de0;--s2:#f47230;--wash:#f6f6f6}
@media(prefers-color-scheme:dark){:root{color-scheme:dark;--bg:#191919;--ink:#efefef;--mute:#9c9c9c;--line:#333;--s1:#338ced;--s2:#e76624;--wash:#222}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,sans-serif}
main{max-width:1040px;margin:0 auto;padding:40px 24px 80px}h1{font-size:22px;margin:0}h2{font-size:16px;margin:44px 0 4px}
p{margin:4px 0;max-width:70ch}.mute{color:var(--mute)}.says{font-size:19px;margin:20px 0 4px;max-width:60ch}
.wrap{overflow-x:auto}table{border-collapse:collapse;width:100%;margin-top:12px;font-variant-numeric:tabular-nums}
th,td{text-align:right;padding:7px 10px;border-bottom:1px solid var(--line);white-space:nowrap}th{font-weight:500;color:var(--mute)}
th:first-child,td:first-child{text-align:left;padding-left:0}td.l,th.l{text-align:left}a{color:inherit}
.key{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:8px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(400px,1fr));gap:28px 40px;margin-top:16px}
figure{margin:0}figcaption{font-size:14px}svg{display:block;width:100%;height:auto;overflow:visible}svg text{fill:var(--mute);font-size:11px}
.dot{fill:var(--s1);stroke:var(--bg);stroke-width:2}.hit{fill:transparent;outline:none}.hit:hover+.dot,.hit:focus+.dot{r:6}
.bar{display:grid;grid-template-columns:130px 1fr 48px;gap:12px;align-items:center;margin:8px 0}.bar i{display:block;height:16px;border-radius:0 4px 4px 0;background:var(--s1)}
#tip{position:fixed;pointer-events:none;background:var(--ink);color:var(--bg);padding:4px 8px;border-radius:4px;font-size:13px;opacity:0}
summary{cursor:pointer;color:var(--mute);margin-top:16px}
"""
JS = """
const tip=document.getElementById('tip');for(const h of document.querySelectorAll('[data-t]')){
const on=()=>{const b=h.getBoundingClientRect();tip.textContent=h.dataset.t;tip.style.opacity=1;
tip.style.left=Math.min(innerWidth-tip.offsetWidth-8,Math.max(8,b.x+b.width/2-tip.offsetWidth/2))+'px';tip.style.top=(b.y+b.height/2-40)+'px'};
h.addEventListener('pointerenter',on);h.addEventListener('focus',on);for(const e of['pointerleave','blur'])h.addEventListener(e,()=>tip.style.opacity=0)}
"""


def table(head, rows, left=(0,)):
    """rows hold ready HTML; every value from the log is escaped by the caller."""
    cls = lambda i: ' class="l"' if i in left else ""
    return ('<div class="wrap"><table><tr>' + "".join(f"<th{cls(i)}>{h}</th>" for i, h in enumerate(head)) + "</tr>"
            + "".join("<tr>" + "".join(f"<td{cls(i)}>{c}</td>" for i, c in enumerate(r)) + "</tr>" for r in rows) + "</table></div>")


def line_chart(title, pts, fmt):
    """One series over weeks: pts = [(week, value or None)]."""
    pts = [(w, v) for w, v in pts if v is not None]
    if len(pts) < 2:
        return ""
    W, H, L, B = 320, 130, 40, 20
    raw = max(v for _, v in pts) or 1
    step = 10 ** math.floor(math.log10(raw))
    top = next(m * step for m in (1, 2, 4, 5, 10) if m * step >= raw)
    x = lambda i: L + 6 + i * (W - L - 16) / (len(pts) - 1)
    y = lambda v: H - B - v / top * (H - B - 10)
    grid = "".join(f'<line x1="{L}" x2="{W}" y1="{y(t):.1f}" y2="{y(t):.1f}" stroke="var(--line)"/><text x="{L - 6}" y="{y(t) + 4:.1f}" text-anchor="end">{fmt(t)}</text>'
                   for t in (0, top / 2, top))
    path = " ".join(f"{'L' if i else 'M'}{x(i):.1f},{y(v):.1f}" for i, (_, v) in enumerate(pts))
    dots = "".join(f'<circle class="hit" tabindex="0" cx="{x(i):.1f}" cy="{y(v):.1f}" r="12" data-t="{w}: {fmt(v)}"/><circle class="dot" cx="{x(i):.1f}" cy="{y(v):.1f}" r="4"/>'
                   for i, (w, v) in enumerate(pts))
    ends = "".join(f'<text x="{x(i):.1f}" y="{H - 4}" text-anchor="{a}">{pts[i][0][5:]}</text>' for i, a in ((0, "start"), (len(pts) - 1, "end")))
    return (f'<figure><figcaption>{title}</figcaption><svg viewBox="0 0 {W} {H}" role="img" aria-label="{title} by week">{grid}'
            f'<path d="{path}" fill="none" stroke="var(--s1)" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>{dots}{ends}</svg></figure>')


def page(runs, seen):
    status, says = decide(runs, seen)
    mode = load(CONFIG, {}).get("flow", "full")
    tr = trend(runs, seen)
    big = [(w, s) for w, s in tr if s["n"] >= 3]  # one run is not a week's median
    pct = lambda a, b: 100 * a / b if b else None
    p0 = lambda v: f"{v:.0f}%"
    cols = ["runs", "min", "rework", "clean first review", "escaped bugs", "closed unmerged"]
    cells = lambda s: [s["n"], num(s["min"]), part(s["rework"], s["n"]), part(*s["clean"]), part(s["escaped"], s["soaked"]), s["closed"]]
    ab = ""
    if mode == "ab" or in_test(runs):
        rows = []
        for a, c in zip(EXP["arms"], ("--s1", "--s2")):
            s = arm_stats([r for r in in_test(runs) if r["state"]["flow"] == a], seen)
            v = cells(s)
            rows.append([f'<span class="key" style="background:var({c})"></span>{a}', f"{v[0]} of {EXP['per_arm']}", num(s["spend"]), *v[1:], s["aborted"]])
        ab = f'<p class="says">{E(says)}</p>' + table(["flow", "runs", "spend", *cols[1:], "aborted"], rows)
    else:
        ab = '<p class="says">No A/B test is on. Start one with <code>/anderson:eval ab</code>.</p>'
    charts = "".join([line_chart("Seat tokens per run (median)", [(w, s["tokens"]) for w, s in big], num),
                      line_chart("Machine minutes per run (median)", [(w, s["min"]) for w, s in big], num),
                      line_chart("Runs that needed rework", [(w, pct(s["rework"], s["n"])) for w, s in big], p0),
                      line_chart("Runs with an escaped bug", [(w, pct(s["escaped"], s["soaked"])) for w, s in big], p0)])
    stage = Counter()
    for r in runs:
        if r.get("billed"):
            for k, c in r["cost"].items():
                stage[{"plan_gate": "plan_review", "diff_gate": "diff_review", "rework": "implement"}.get(k, k)] += c["billed"]
            stage["orchestrator"] += (r.get("orchestrator") or {}).get("billed", 0)
    total = sum(stage.values())
    bars = "".join(f'<div class="bar"><span>{E(k)}</span><i style="width:{100 * v / stage.most_common(1)[0][1]:.0f}%"></i><span>{100 * v / total:.0f}%</span></div>'
                   for k, v in stage.most_common(6) if v)
    def split(key):
        g = defaultdict(list)
        for r in runs:
            g[key(r)].append(r)
        return [[E(str(k)), num(s["tokens"]), *cells(s)] for k, s in sorted(((k, arm_stats(v, seen)) for k, v in g.items()), key=lambda x: -x[1]["n"])]
    head = ["seat tokens", *cols]
    recent = [[E(r["ts"][:10]), (f'<a href="{E(pr_of(r))}">{E(str(r["state"].get("task", "?"))[:44])}</a>' if pr_of(r) else E(str(r["state"].get("task", "?"))[:44])),
               E(r["state"].get("tier", "?")), E(r["state"].get("flow", "–")), num(r.get("tokens")), num(r["duration_ms"] / 6e4 if r.get("duration_ms") else None),
               runlog.rework_rounds(r["state"]), num(seen.get(pr_of(r), {}).get("lines")), {1: "yes", 0: "no"}.get(seen.get(pr_of(r), {}).get("escaped"), "–")] for r in runs[-30:][::-1]]
    return f"""<!DOCTYPE html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>anderson evals</title><style>{CSS}</style><main>
<h1>anderson evals</h1><p class="mute">{len(runs)} runs, updated {time.strftime('%Y-%m-%d %H:%M')}. Local file, never uploaded.</p>
<h2>{E(EXP['question'])}</h2>{ab}
<h2>Is it getting better?</h2><p class="mute">By week, weeks with 3 runs or more.</p><div class="grid">{charts}</div>
<details><summary>Same numbers as a table</summary>{table(["week", *head], [[w, num(s['tokens']), *cells(s)] for w, s in tr])}</details>
<h2>Where the spend goes</h2><p class="mute">Billing-weighted tokens, runs since 0.79.0. The main session is counted since 0.83.0.</p>{bars}
<h2>By tier</h2>{table(["tier", *head], split(lambda r: r["state"].get("tier", "?")))}
<h2>By kind of task</h2>{table(["kind", *head], split(lambda r: kind_of(r, seen)))}
<h2>By area</h2>{table(["area", *head], split(lambda r: seen.get(pr_of(r), {}).get("area", "?")))}
<h2>Last 30 runs</h2>{table(["date", "task", "tier", "flow", "seat tokens", "min", "rework", "source lines", "escaped"], recent, left=(0, 1, 2, 3))}
<p class="mute" style="margin-top:32px">Escaped bug: within {SOAK_DAYS} days of the merge, a PR titled fix, revert or hotfix replaced {MIN_LINES} or more lines this PR had added. It misses bugs fixed later or by adding code, and counts some follow-up polish.</p>
</main><div id="tip"></div><script>{JS}</script></html>"""


def report(fetch=True, weekly=False):
    runs = all_runs()
    seen = outcomes(runs) if fetch else load(CACHE, {}).get("prs", {})
    os.makedirs(DIR, exist_ok=True)
    with open(PAGE, "w", encoding="utf-8") as f:
        f.write(page(runs, seen))
    cfg = load(CONFIG, {})
    cfg["last"] = time.time()
    if weekly:
        cfg["notice"] = f"anderson evals · {decide(runs, seen)[1]} → /anderson:eval"
    save(CONFIG, cfg)
    return card(runs, seen)


def hook():
    """Only while an A/B test is on: a weekly refresh, detached; the next session start shows its one-line notice."""
    cfg = load(CONFIG, {})
    if cfg.get("flow") != "ab":
        return
    if cfg.get("notice"):
        print(json.dumps({"systemMessage": cfg.pop("notice")}))
        save(CONFIG, cfg)
    elif time.time() - max(cfg.get("last", 0), cfg.get("tried", 0)) > WEEK:
        cfg["tried"] = time.time()  # claimed first: several sessions can start at once
        save(CONFIG, cfg)
        subprocess.Popen([sys.executable, os.path.abspath(__file__), "report", "--weekly"], stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)


def main():
    ap = argparse.ArgumentParser(description="A/B test anderson's flow and report on real runs.")
    ap.add_argument("cmd", nargs="?", default="report", choices=("report", "ab", "full", "lean", "assign", "hook"))
    ap.add_argument("task_dir", nargs="?")
    ap.add_argument("--open", action="store_true")
    ap.add_argument("--no-fetch", action="store_true")
    ap.add_argument("--weekly", action="store_true", help=argparse.SUPPRESS)
    a = ap.parse_args()
    if a.cmd == "hook":
        try:
            hook()
        except Exception:
            pass  # an eval is never worth breaking a session start
    elif a.cmd == "assign":
        if not a.task_dir:
            ap.error("assign needs a task dir")
        print(assign(a.task_dir))
    elif a.cmd in ("ab", "full", "lean"):
        save(CONFIG, {**load(CONFIG, {}), "flow": a.cmd})
        print(progress() + " · new NORMAL and HARD tasks alternate from now on" if a.cmd == "ab" else f"flow pinned: {a.cmd}")
    else:
        if not all_runs():
            print(f"no runs logged yet ({runlog.LOG})")
            return
        print(report(fetch=not a.no_fetch, weekly=a.weekly))
        if a.open:
            webbrowser.open("file://" + PAGE)


if __name__ == "__main__":
    main()
