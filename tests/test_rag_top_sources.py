"""top_sources must not let one runbook crowd out the rest.

A runbook with many matching sections can fill any fixed chunk
window on its own. top_sources promises one entry per runbook, so
it has to look past those chunks to find the next matching source.
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

from rag import RunbookRAG  # noqa: E402


def write_runbooks(folder):
    # alpha.md matches strongly in every section; other.md matches
    # weakly, once. With a small chunk window other.md is invisible.
    chunks = ["# Alpha\n\nalpha beta gamma alpha beta gamma"]
    for i in range(8):
        chunks.append(
            f"## Section {i}\n\nalpha beta gamma alpha beta gamma delta{i}"
        )
    with open(os.path.join(folder, "alpha.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(chunks))
    with open(os.path.join(folder, "other.md"), "w", encoding="utf-8") as fh:
        fh.write(
            "# Other\n\n## Notes\n\nalpha mentioned once among many "
            "unrelated words about cooking gardening travel weather "
            "music history geography sports finance"
        )


class TopSourcesCrowdingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        write_runbooks(self.tmp.name)
        self.rag = RunbookRAG(self.tmp.name)

    def test_second_source_is_not_crowded_out(self):
        sources = self.rag.top_sources("alpha beta gamma", k=2)
        self.assertEqual(
            [s["source"] for s in sources], ["alpha.md", "other.md"]
        )
        self.assertGreater(sources[0]["score"], sources[1]["score"])

    def test_k_one_still_returns_only_the_best(self):
        sources = self.rag.top_sources("alpha beta gamma", k=1)
        self.assertEqual([s["source"] for s in sources], ["alpha.md"])


if __name__ == "__main__":
    unittest.main()
