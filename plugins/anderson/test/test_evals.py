"""evals.py: arms stay balanced, the verdict follows the numbers, escaped bugs are matched by line. No network."""
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest

BIN = os.path.join(os.path.dirname(__file__), "..", "bin")
TMP = tempfile.mkdtemp()
os.environ["ANDERSON_RUNLOG"] = os.path.join(TMP, "runs.jsonl")
sys.path.insert(0, BIN)
for name in ("runlog", "evals"):
    sys.modules.pop(name, None)
import evals  # noqa: E402

STATE = "# Pipeline state\n<!-- STATE:START -->\ntask:            {task}\ntier:            {tier}\n{extra}<!-- STATE:END -->\n\n## Done so far\n"


def run(flow, i, billed=1000, escaped=0, tier="hard", days=20, exp=evals.EXP["id"]):
    url = f"https://github.com/o/r/pull/{flow}{i}".replace("full", "1").replace("lean", "2")
    r = {"ts": "2026-12-01T10:00:00", "outcome": "shipped", "mode": "gated", "pr": url, "crew_tally": {}, "size_k": 100,
         "billed": billed, "orchestrator": {"billed": billed}, "tokens": billed * 5, "duration_ms": 600000, "cost": {"plan": {"tokens": 1, "ms": 1, "billed": billed}},
         "state": {"task": f"{flow}-{i}", "tier": tier, "flow": flow, "experiment": exp, "iteration": "2"}, "blocking": [1, 0]}
    return r, url, {"state": "MERGED", "merged": time.time() - days * 86400, "escaped": escaped if days > 7 else None, "lines": 100, "area": "ui", "title": "feat: x"}


def world(n_full, n_lean, full=1000, lean=1000, bugs=(0, 0), **kw):
    rows = [run("full", i, full + i * 10, int(i < bugs[0]), **kw) for i in range(n_full)]
    rows += [run("lean", i, lean + i * 10, int(i < bugs[1]), **kw) for i in range(n_lean)]
    return [r for r, _, _ in rows], {u: o for _, u, o in rows}


class TestAssign(unittest.TestCase):
    def setUp(self):
        for p in (evals.CONFIG, evals.ASSIGNED, evals.CACHE):
            if os.path.exists(p):
                os.remove(p)

    def task(self, name, tier="hard", extra=""):
        d = os.path.join(TMP, name)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "state.md"), "w") as f:
            f.write(STATE.format(task=name, tier=tier, extra=extra))
        return d

    def flow(self, d):
        with open(os.path.join(d, "state.md")) as f:
            return evals.runlog.state_of(f.read())

    def test_off_by_default(self):
        d = self.task("a")
        self.assertEqual(evals.assign(d), "flow: full")
        self.assertNotIn("experiment", self.flow(d))

    def test_arms_stay_balanced_inside_each_tier(self):
        evals.save(evals.CONFIG, {"flow": "ab"})
        got = {"hard": [], "normal": []}
        for i in range(20):
            for tier in got:
                d = self.task(f"{tier}{i}", tier)
                evals.assign(d)
                got[tier].append(self.flow(d)["flow"])
        for tier, flows in got.items():
            self.assertEqual(flows.count("full"), 10, tier)

    def test_the_arm_never_changes_once_set(self):
        evals.save(evals.CONFIG, {"flow": "ab"})
        d = self.task("sticky")
        evals.assign(d)
        first = self.flow(d)
        for _ in range(5):
            evals.assign(d)
        self.assertEqual(self.flow(d), first)
        self.assertEqual(len(evals.lines_of(evals.ASSIGNED)), 1)

    def test_who_is_left_out(self):
        evals.save(evals.CONFIG, {"flow": "ab"})
        for name, tier, extra in (("t", "trivial", ""), ("c", "critical", ""), ("s", "hard", "slice:           2/3\n"), ("m", "hard", "mode:            auto\n")):
            d = self.task(name, tier, extra)
            evals.assign(d)
            self.assertEqual((self.flow(d)["flow"], self.flow(d).get("experiment")), ("full", None), name)

    def test_the_tier_must_be_known_and_its_case_does_not_matter(self):
        evals.save(evals.CONFIG, {"flow": "ab"})
        d = self.task("early", "pending")
        self.assertIn("flow not set", evals.assign(d))
        self.assertNotIn("flow", self.flow(d))
        d = self.task("caps", "HARD")
        evals.assign(d)
        self.assertEqual(self.flow(d)["experiment"], evals.EXP["id"])

    def test_pinned_lean_never_reaches_critical(self):
        evals.save(evals.CONFIG, {"flow": "lean"})
        self.assertEqual(evals.assign(self.task("x", "hard")), "flow: lean")
        self.assertEqual(evals.assign(self.task("y", "critical")), "flow: full")


class TestDecide(unittest.TestCase):
    def status(self, *a, **kw):
        return evals.decide(*world(*a, **kw))[0]

    def test_waits_for_enough_runs_then_for_the_soak(self):
        self.assertEqual(self.status(19, 30, lean=300), "running")
        self.assertEqual(self.status(20, 20, lean=300, days=2), "soaking")

    def test_cheaper_and_as_safe_is_adopted(self):
        status, says = evals.decide(*world(20, 20, full=1000, lean=500, bugs=(3, 3)))
        self.assertEqual(status, "adopt")
        self.assertRegex(says, r"lean costs 4\d% less \(90% interval: 4\d% to 4\d% less\)")

    def test_cheaper_but_leaky_is_not(self):
        self.assertEqual(self.status(20, 20, lean=500, bugs=(1, 4)), "stop")
        self.assertNotEqual(self.status(20, 20, lean=500, bugs=(1, 3)), "adopt")

    def test_leaks_stop_the_test_early(self):
        self.assertEqual(self.status(6, 6, bugs=(0, 3)), "stop")

    def test_no_difference_extends_then_keeps_full(self):
        self.assertEqual(self.status(20, 20), "extend")
        self.assertEqual(self.status(30, 30), "keep")
        self.assertEqual(self.status(20, 20, lean=2000), "keep")

    def test_no_bug_data_is_never_no_bugs(self):
        runs, seen = world(20, 20, lean=500)
        self.assertEqual(evals.decide(runs, {})[0], "soaking")  # offline, or no gh
        for o in seen.values():
            o.update(state="OPEN", merged=None, escaped=None)
        self.assertEqual(evals.decide(runs, seen)[0], "soaking")

    def test_cheaper_with_two_more_bugs_says_why_not(self):
        status, says = evals.decide(*world(20, 20, lean=500, bugs=(1, 3)))
        self.assertEqual(status, "keep")
        self.assertIn("3/20 vs 1/20", says)

    def test_aborted_runs_never_make_an_arm_look_cheap(self):
        runs, seen = world(20, 20)
        cheap = [dict(run("lean", 50 + i, billed=10)[0], outcome="aborted:budget") for i in range(10)]
        self.assertEqual(evals.decide(runs + cheap, seen)[1], evals.decide(runs, seen)[1])
        runs, seen = world(20, 20, lean=500)
        self.assertEqual(evals.decide(runs, seen)[0], "adopt")
        status, says = evals.decide(runs + cheap, seen)
        self.assertEqual((status, "aborts more (10 vs 0)" in says), ("keep", True))

    def test_the_verdict_is_read_at_20_and_30_only(self):
        runs, seen = world(20, 20)
        late = [run("lean", 60 + i, billed=1)[0] for i in range(9)]
        for r in late:
            r["ts"] = "2026-12-20T10:00:00"
        more = [dict(run("full", 60 + i)[0], ts="2026-12-20T10:00:00") for i in range(9)]
        self.assertEqual(evals.decide(runs + late + more, seen)[1], evals.decide(runs, seen)[1])

    def test_a_task_split_after_its_arm_was_drawn_is_out(self):
        runs, seen = world(20, 20, lean=300)
        for r in runs[-5:]:
            r["state"]["slice"] = "1/3"
        self.assertIn("lean 15/20", evals.decide(runs, seen)[1])

    def test_other_experiments_do_not_count(self):
        self.assertEqual(self.status(30, 30, lean=300, exp="old"), "running")

    def test_a_run_without_the_main_session_cost_has_no_spend(self):
        r = run("full", 1)[0]
        self.assertEqual(evals.spend(r), 2000)
        del r["orchestrator"]
        self.assertIsNone(evals.spend(r))


class TestEscapes(unittest.TestCase):
    PATCH = "@@ -1 +1 @@\n+const total = items.reduce(sum, 0)\n+const label = formatCurrency(total)\n+return { total, label, currency }\n+}"

    def patches(self, removed):
        return {"pr": {"add": {"a.ts": evals.digest(self.PATCH, "+")}, "rem": {}},
                "fix": {"add": {}, "rem": {"a.ts": evals.digest(removed, "-")}}}

    def check(self, removed, day=2, age=20):
        out = {"merged": time.time() - age * 86400}
        return evals.escapes("pr", out, [{"url": "fix", "merged": out["merged"] + day * 86400}], self.patches(removed))

    def test_a_fix_that_replaces_our_lines_counts_and_a_nearby_one_does_not(self):
        self.assertEqual(self.check(self.PATCH.replace("\n+", "\n-")), 1)
        self.assertEqual(self.check("-const somethingElse = entirely()\n-const total = items.reduce(sum, 0)"), 0)

    def test_window(self):
        self.assertEqual(self.check(self.PATCH.replace("\n+", "\n-"), day=9), 0)
        self.assertIsNone(self.check("-nothing", age=3))

    def test_unknown_patch_is_unknown_not_clean(self):
        out = {"merged": time.time() - 20 * 86400}
        self.assertIsNone(evals.escapes("pr", out, [{"url": "gone", "merged": out["merged"] + 9}], self.patches("")))

    def test_cache_holds_no_source_text(self):
        self.assertTrue(all(re.fullmatch(r"[0-9a-f]{10}", h) for h in evals.digest(self.PATCH, "+")))
        self.assertEqual(len(evals.digest(self.PATCH, "+")), 3)  # the lone brace is too short to match on


class TestReport(unittest.TestCase):
    def cli(self, *args, tmp):
        return subprocess.run([sys.executable, os.path.join(BIN, "evals.py"), *args], capture_output=True, text=True,
                              env=dict(os.environ, ANDERSON_RUNLOG=os.path.join(tmp, "runs.jsonl")), check=True).stdout

    def test_card_page_and_hook(self):
        tmp = tempfile.mkdtemp()
        self.assertEqual(self.cli("hook", tmp=tmp), "")  # silent for anyone who never turned it on
        self.assertIn("no runs logged yet", self.cli("report", tmp=tmp))
        runs, seen = world(3, 2)
        runs[0]["state"]["task"] = "<script>alert(1)</script>"
        old = {"outcome": "shipped", "ts": "2026-11-20T10:00:00", "mode": "gated", "pr": None, "state": {"tier": "normal", "iteration": "1"}, "crew_tally": {}}
        with open(os.path.join(tmp, "runs.jsonl"), "w") as f:
            f.write("\n".join(map(json.dumps, [old, *runs, {"outcome": "shipped", "state": {}}])) + "\nnot json\n")
        with open(os.path.join(tmp, "outcomes.json"), "w") as f:
            json.dump({"prs": seen}, f)
        self.assertIn("full 3/20 · lean 2/20", self.cli("ab", tmp=tmp))
        out = self.cli("report", "--no-fetch", "--weekly", tmp=tmp)
        self.assertIn("RUNNING · Too early to call: full 3/20, lean 2/20", out)
        with open(os.path.join(tmp, "evals.html")) as f:
            page = f.read()
        self.assertNotIn("<script>alert", page)
        self.assertIn("Is it getting better?", page)
        self.assertIn("Too early to call", json.loads(self.cli("hook", tmp=tmp))["systemMessage"])
        self.assertEqual(self.cli("hook", tmp=tmp), "")  # said once
        self.assertIn("flow pinned: full", self.cli("full", tmp=tmp))


if __name__ == "__main__":
    unittest.main()
