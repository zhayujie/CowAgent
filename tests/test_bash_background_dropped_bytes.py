"""Ring-buffer eviction in background bash jobs must only count lost unread bytes."""

import unittest

from agent.tools.bash import background


class TestRingBufferDroppedBytes(unittest.TestCase):
    def _make_job(self):
        return background._Job("bash_buf", "cmd", None)

    def test_evicting_already_read_bytes_reports_zero_dropped(self):
        job = self._make_job()
        cap = background._MAX_BUFFER_BYTES
        first_len = cap - 56 * 1024
        second_len = 100 * 1024

        job.append(b"A" * first_len)
        out1, drop1 = job.take_new_output()
        self.assertEqual(len(out1), first_len)
        self.assertEqual(drop1, 0)

        job.append(b"B" * second_len)
        out2, drop2 = job.take_new_output()
        self.assertEqual(out2, "B" * second_len)
        self.assertEqual(drop2, 0)

    def test_partial_overflow_counts_only_unread_evicted_bytes(self):
        job = self._make_job()
        cap = background._MAX_BUFFER_BYTES
        read_len = 50 * 1024
        unread_len = cap + 44 * 1024

        job.append(b"A" * read_len)
        out1, drop1 = job.take_new_output()
        self.assertEqual(len(out1), read_len)
        self.assertEqual(drop1, 0)

        job.append(b"B" * unread_len)
        out2, drop2 = job.take_new_output()
        self.assertEqual(len(out2), cap)
        self.assertEqual(drop2, unread_len - cap)

    def test_unread_overflow_reports_full_overflow(self):
        job = self._make_job()
        cap = background._MAX_BUFFER_BYTES
        extra = 4096

        job.append(b"X" * (cap + extra))
        out, drop = job.take_new_output()
        self.assertEqual(len(out), cap)
        self.assertEqual(drop, extra)


if __name__ == "__main__":
    unittest.main()
