"""Tests that frontend text is escaped before it goes into innerHTML.

escHtml used to escape only "<", so narration text that literally reads
"&lt;" rendered as "<" in the timeline. The ask box also had its own
inline copy of the same half-escape, and printed the narrator mode raw.
"""
import json
import os
import re
import subprocess
import unittest

FRONTEND = os.path.join(
    os.path.dirname(__file__), "..", "frontend", "index.html"
)


def _frontend_html():
    with open(FRONTEND, encoding="utf-8") as fh:
        return fh.read()


def _esc_html_source():
    m = re.search(r"(function escHtml\(s\) \{.*?\n\})", _frontend_html(), re.S)
    assert m, "escHtml not found in frontend"
    return m.group(1)


def _run_esc(text):
    script = (
        _esc_html_source()
        + f"\nconsole.log(escHtml({json.dumps(text)}));\n"
    )
    out = subprocess.run(
        ["node", "-e", script], capture_output=True, text=True, check=True
    )
    return out.stdout.strip()


class TestFrontendEscape(unittest.TestCase):
    def test_ampersand_is_escaped_before_angle_bracket(self):
        # Real function from the page, run in node. Text that already
        # reads "&lt;" must stay visible as "&lt;", not become "<".
        self.assertEqual(
            _run_esc("use &lt;tag&gt; &copy;"),
            "use &amp;lt;tag&amp;gt; &amp;copy;",
        )
        self.assertEqual(_run_esc("a < b & c"), "a &lt; b &amp; c")

    def test_ask_box_uses_the_shared_escape_helper(self):
        html = _frontend_html()
        # No inline half-escape left, and the mode is escaped too.
        self.assertNotIn('.replace(/</g,"&lt;")', html)
        self.assertIn("${escHtml(q)}", html)
        self.assertIn("${escHtml(r.mode", html)


if __name__ == "__main__":
    unittest.main()
