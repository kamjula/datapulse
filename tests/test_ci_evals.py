"""Unit tests for the CI eval coverage check (backend/ci_evals.py)."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend.ci_evals import CASES, coverage_problems


class CoverageProblemsTest(unittest.TestCase):
    def make_kb(self, names):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for name in names:
            with open(os.path.join(tmp.name, name + ".md"), "w") as fh:
                fh.write("# runbook\n")
        return tmp.name

    def test_real_cases_cover_every_runbook(self):
        self.assertEqual(coverage_problems(), [])

    def test_new_runbook_without_a_case_is_flagged(self):
        kb = self.make_kb([name for name, _ in CASES] + ["disk_full"])
        self.assertEqual(
            coverage_problems(kb_path=kb),
            ["no eval case for runbook disk_full.md"],
        )

    def test_case_without_a_runbook_is_flagged(self):
        kb = self.make_kb(["timeout"])
        problems = coverage_problems(cases=[("timeout", "log"), ("gone", "log")],
                                     kb_path=kb)
        self.assertEqual(problems, ["eval case gone has no runbook"])

    def test_duplicate_case_is_flagged_once(self):
        kb = self.make_kb(["timeout"])
        cases = [("timeout", "a"), ("timeout", "b"), ("timeout", "c")]
        self.assertEqual(coverage_problems(cases=cases, kb_path=kb),
                         ["duplicate eval case for timeout"])


if __name__ == "__main__":
    unittest.main()
