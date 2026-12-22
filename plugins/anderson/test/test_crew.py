"""crew.py summons the lens seats from what the diff touches — run it against a real scratch repo."""
import os
import subprocess
import sys
import tempfile
import unittest

CREW = os.path.join(os.path.dirname(__file__), "..", "bin", "crew.py")


def git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


class TestCrew(unittest.TestCase):
    def setUp(self):
        self.repo = tempfile.mkdtemp()
        git(self.repo, "init", "-q")
        git(self.repo, "config", "user.email", "t@t")
        git(self.repo, "config", "user.name", "t")
        os.makedirs(os.path.join(self.repo, "src"))
        self.write("src/list.tsx", "export const a = 1;\nexport function old() { return a; }\n")
        self.write("README.md", "hello\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "base")

    def write(self, rel, text):
        with open(os.path.join(self.repo, rel), "w") as f:
            f.write(text)

    def run_crew(self, tier, *files, hint=None, plan=None, flow=None):
        cmd = [sys.executable, CREW, tier, *files] + (["--hint", hint] if hint else [])
        if plan is not None:
            self.write("plan.md", plan)
            cmd += ["--plan", "plan.md"]
        if flow:
            cmd += ["--flow", flow]
        out = subprocess.run(cmd, cwd=self.repo, capture_output=True, text=True, check=True).stdout
        return {line.split()[0]: line.split()[2] for line in out.splitlines() if line != "none"}

    def test_lean_plan_review_seats_only_hints_and_leaves_the_diff_crew_alone(self):
        plan = "add a route that runs SELECT * FROM users WHERE id\n"
        full = self.run_crew("hard", "src/api/x.ts", plan=plan)
        self.assertIn("security", full)
        self.assertEqual(self.run_crew("hard", "src/api/x.ts", plan=plan, flow="lean"), {})
        self.assertEqual(self.run_crew("hard", "src/api/x.ts", plan=plan, flow="lean", hint="security"), {"security": "lens"})
        self.assertEqual(self.run_crew("critical", "src/api/x.ts", plan=plan, flow="lean"), full)
        self.write("src/list.tsx", "export const a = 2;\n")
        self.assertEqual(self.run_crew("hard", "src/list.tsx", flow="lean"), self.run_crew("hard", "src/list.tsx"))

    def test_docs_only_trivial_summons_nobody(self):
        self.write("README.md", "hello again\n")
        self.assertEqual(self.run_crew("trivial", "README.md"), {})

    def test_new_auth_file_summons_seraph_not_merovingian(self):
        os.makedirs(os.path.join(self.repo, "src/auth"))
        self.write("src/auth/login.ts", "export const login = () => 1;\n")  # untracked
        self.assertEqual(self.run_crew("hard", "src/auth/login.ts"), {"security": "lens"})

    def test_below_hard_diff_patterns_seat_nobody_only_the_hint_does(self):
        self.write("src/list.tsx", "export const a = 1;\nuseEffect(() => fetchAll(), [a]);\n")
        self.assertEqual(self.run_crew("normal", "src/list.tsx"), {})
        self.assertEqual(self.run_crew("normal", "src/list.tsx", hint="performance"),
                         {"performance": "lens-medium"})

    def test_hard_tier_forces_seraph_and_lifts_niobe_to_high(self):
        self.write("src/list.tsx", "export const a = 1;\nexport function old() { return a; }\n"
                                   "setInterval(tick, 10);\n")
        self.assertEqual(self.run_crew("hard", "src/list.tsx"),
                         {"security": "lens", "performance": "lens"})

    def test_hint_adds_a_seat_the_rules_missed_and_ignores_unknown_lenses(self):
        self.write("README.md", "refunds are computed client-side now\n")
        self.assertEqual(self.run_crew("trivial", "README.md", hint="security,bogus"),
                         {"security": "lens"})

    def test_hint_none_changes_nothing(self):
        self.write("README.md", "hello again\n")
        self.assertEqual(self.run_crew("trivial", "README.md", hint="none"), {})

    def test_plan_mode_reads_the_plan_text_not_the_empty_diff(self):
        plan = "## 🛠 How\n- load every order with `prisma.order.findMany()` per customer\n"
        self.assertEqual(self.run_crew("normal", "src/list.tsx", plan=plan),
                         {"performance": "lens-medium"})

    def test_plan_mode_trivial_seats_only_the_hint(self):
        plan = "## 🛠 How\n- load every order with `prisma.order.findMany()` per customer\n"
        self.assertEqual(self.run_crew("trivial", "src/auth/login.ts", plan=plan), {})
        self.assertEqual(self.run_crew("trivial", "src/list.tsx", hint="performance", plan=plan),
                         {"performance": "lens-medium"})

    def test_plan_mode_seats_security_on_path_and_never_merovingian(self):
        self.assertEqual(self.run_crew("normal", "src/auth/login.ts", "src/list.tsx",
                                       hint="leftovers", plan="rename old() and drop it\n"),
                         {"security": "lens"})

    def test_plan_mode_hard_forces_seraph(self):
        self.assertEqual(self.run_crew("hard", "README.md", plan="docs only\n"),
                         {"security": "lens"})


if __name__ == "__main__":
    unittest.main()
