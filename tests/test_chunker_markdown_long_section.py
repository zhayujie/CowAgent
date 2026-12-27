# encoding: utf-8
"""A long markdown section must not reach the embedding API as one input.

chunk_markdown kept each heading's body whole, and a file with no headings as a
single chunk, whatever its size. Embedding APIs cap the size of one input, and
sync() embeds every changed file in one batched call, so one long section made
the whole sync fail and no changed memory or knowledge file was indexed.
"""
import asyncio
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from agent.memory.chunker import TextChunker

BUDGET = TextChunker().max_tokens * TextChunker().chars_per_token
# Room for the tail fold, which may add one short trailing block.
FOLDED_LIMIT = BUDGET + TextChunker.MD_FRAGMENT_MAX + 2

# One heading and a long body, like a pasted article or meeting notes.
LONG_SECTION = "# 会议纪要\n\n" + "\n".join(
    f"第{i}段：" + "这是一段很长的会议记录内容。" * 20 for i in range(40)
)


class TestLongSectionIsSplit(unittest.TestCase):
    def setUp(self):
        self.c = TextChunker()

    def _assert_fits_and_keeps_text(self, md):
        chunks = self.c.chunk_markdown(md)
        lines = md.split("\n")
        for ch in chunks:
            self.assertLessEqual(len(ch.text), FOLDED_LIMIT)
            self.assertGreaterEqual(ch.start_line, 1)
            self.assertLessEqual(ch.end_line, len(lines))
        joined = "\n".join(ch.text for ch in chunks)
        for number, line in enumerate(lines, start=1):
            if len(line) > BUDGET:
                # Hard-split into pieces that all start at this line; the
                # last piece may run on into the next section.
                pieces = [ch.text for ch in chunks if ch.start_line == number]
                self.assertTrue("".join(pieces).startswith(line))
            else:
                self.assertIn(line, joined)
        return chunks

    def test_long_section_under_one_heading(self):
        self.assertGreater(len(LONG_SECTION), 5 * BUDGET)
        chunks = self._assert_fits_and_keeps_text(LONG_SECTION)
        self.assertGreater(len(chunks), 1)
        self.assertTrue(chunks[0].text.startswith("# 会议纪要"))

    def test_long_file_without_headings(self):
        md = "\n".join("没有标题的长笔记，第%d行。" % i * 10 for i in range(100))
        self.assertGreater(len(md), 5 * BUDGET)
        self._assert_fits_and_keeps_text(md)

    def test_one_long_line_gets_distinct_parts(self):
        md = "# 摘录\n\n" + "一整段没有换行的文字。" * 1000 + "\n\n# 后记\n\n短。"
        chunks = self._assert_fits_and_keeps_text(md)
        keys = [(ch.start_line, ch.end_line, ch.part) for ch in chunks]
        self.assertEqual(len(keys), len(set(keys)))

    def test_folded_tail_preserves_a_word_across_the_split(self):
        line = "x" * (BUDGET - 3) + "invoice"
        chunks = self.c.chunk_markdown(line)
        self.assertEqual(len(chunks), 1)
        self.assertEqual(chunks[0].text, line)
        self.assertEqual((chunks[0].start_line, chunks[0].end_line), (1, 1))

    def test_dropped_whitespace_part_keeps_separator(self):
        md = "# Title\nword\n" + " " * BUDGET + "tail"
        chunks = self.c.chunk_markdown(md)
        self.assertEqual(len(chunks), 1)
        self.assertEqual(chunks[0].text, "# Title\nword\n\ntail")

        gapped = "a" * BUDGET + " " * BUDGET + "tail"
        chunks = self.c.chunk_markdown(gapped)
        self.assertEqual(len(chunks), 1)
        self.assertEqual(chunks[0].text, "a" * BUDGET + "\n\ntail")

    def test_sections_within_budget_are_unchanged(self):
        md = "\n".join([
            "# A", "a" * 1000,
            "# B", "b" * 1000,
            "# C", "c" * 1000,
        ])
        chunks = self.c.chunk_markdown(md)
        self.assertEqual([(ch.start_line, ch.end_line) for ch in chunks],
                         [(1, 2), (3, 4), (5, 6)])


class TestSyncWithLongSection(unittest.TestCase):
    def test_sync_indexes_files_when_one_has_a_long_section(self):
        import config
        config.load_config()
        from agent.memory.config import MemoryConfig
        from agent.memory.embedding.provider import EmbeddingProvider
        from agent.memory.manager import MemoryManager

        class LimitedEmbed(EmbeddingProvider):
            """Rejects an over-long input, as an embedding API does."""

            @property
            def dimensions(self):
                return 3

            def embed(self, text):
                if len(text) > FOLDED_LIMIT:
                    raise ValueError("Embedding API request failed: 400 - input too long")
                return [0.1, 0.2, 0.3]

            def embed_batch(self, texts):
                return [self.embed(t) for t in texts]

        ws = tempfile.mkdtemp()
        os.makedirs(os.path.join(ws, "knowledge"))
        with open(os.path.join(ws, "knowledge", "notes.md"), "w", encoding="utf-8") as f:
            f.write(LONG_SECTION)
        with open(os.path.join(ws, "MEMORY.md"), "w", encoding="utf-8") as f:
            f.write("# 偏好\n\n用户喜欢简短的回答。\n")

        manager = MemoryManager(MemoryConfig(workspace_root=ws), embedding_provider=LimitedEmbed())
        try:
            asyncio.run(manager.sync())
            paths = {row["path"] for row in manager.storage.conn.execute("SELECT path FROM chunks")}
            self.assertIn("MEMORY.md", paths)
            self.assertIn("knowledge/notes.md", paths)
        finally:
            manager.close()


if __name__ == "__main__":
    unittest.main()
