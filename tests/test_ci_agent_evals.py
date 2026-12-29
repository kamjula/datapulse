"""Unit tests for the CI agent eval gate (backend/ci_agent_evals.py).

The harness promises three checks, the third being that every run's
trace contains all five steps in order. These tests pin that promise
to the exit code: a run with a missing step must fail the gate even
when the category and verification look right.
"""
import io
import os
import sys
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import backend.ci_agent_evals as ci_agent_evals  # noqa: E402
from backend.ci_agent import STEPS  # noqa: E402
from backend.ci_evals import CASES, UNRELATED_LOG  # noqa: E402

CATEGORY_BY_LOG = {log: category for category, log in CASES}


def fake_agent(short_trace_on):
    """An agent that is always right, but drops a trace step where told."""
    def run(log_text):
        steps = STEPS[:-1] if log_text in short_trace_on else STEPS
        trace = [{"step": step} for step in steps]
        if log_text == UNRELATED_LOG:
            report = {"status": "abstain", "category": None, "verified": False}
        else:
            report = {"status": "ok",
                      "category": CATEGORY_BY_LOG[log_text],
                      "verified": True}
        return {"report": report, "trace": trace}
    return run


class EvalGateTest(unittest.TestCase):
    def run_main(self, short_trace_on):
        with patch.object(ci_agent_evals, "run_ci_agent",
                          fake_agent(short_trace_on)):
            with redirect_stdout(io.StringIO()):
                return ci_agent_evals.main()

    def test_complete_traces_pass(self):
        self.assertEqual(self.run_main(short_trace_on=set()), 0)

    def test_missing_step_on_a_case_fails_the_gate(self):
        # right category, verified, but the report step never ran
        self.assertEqual(self.run_main(short_trace_on={CASES[0][1]}), 1)

    def test_missing_step_on_the_unrelated_log_fails_the_gate(self):
        # abstaining is not enough if the graph did not run in full
        self.assertEqual(self.run_main(short_trace_on={UNRELATED_LOG}), 1)


if __name__ == "__main__":
    unittest.main()
