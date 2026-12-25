# encoding:utf-8
"""
The Edit tool's replaceAll is a JSON boolean, but models sometimes quote it.
"replaceAll": "false" must not replace every occurrence: bool("false") is True.
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from agent.tools.edit.edit import Edit


class TestEditQuotedReplaceAll(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.mkdtemp()
        self.path = os.path.join(self.work, "config.txt")
        self.original = "port = 80\nbackup_port = 80\n"
        with open(self.path, "w", encoding="utf-8") as f:
            f.write(self.original)
        self.tool = Edit({"cwd": self.work})

    def _read(self):
        with open(self.path, "r", encoding="utf-8") as f:
            return f.read()

    def _edit(self, replace_all):
        return self.tool.execute_tool({
            "path": self.path, "oldText": "80", "newText": "8080",
            "replaceAll": replace_all,
        })

    def test_quoted_false_keeps_the_uniqueness_check(self):
        for value in ("false", "False", " false ", "0"):
            with self.subTest(value=value):
                result = self._edit(value)
                self.assertEqual(result.status, "error", result.result)
                self.assertIn("2 occurrences", result.result)
                self.assertEqual(self._read(), self.original)

    def test_quoted_true_replaces_every_occurrence(self):
        for value in ("true", "True", "1"):
            with self.subTest(value=value):
                with open(self.path, "w", encoding="utf-8") as f:
                    f.write(self.original)
                result = self._edit(value)
                self.assertEqual(result.status, "success", result.result)
                self.assertEqual(self._read(), "port = 8080\nbackup_port = 8080\n")

    def test_boolean_values_still_work(self):
        self.assertEqual(self._edit(False).status, "error")
        self.assertEqual(self._read(), self.original)
        self.assertEqual(self._edit(True).status, "success")
        self.assertEqual(self._read(), "port = 8080\nbackup_port = 8080\n")


if __name__ == "__main__":
    unittest.main()
