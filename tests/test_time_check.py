import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from common.time_check import time_checker
from config import Config


class TimeCheckerTest(unittest.TestCase):
    @staticmethod
    def _handler(calls):
        @time_checker
        def handler(_self):
            calls.append("handled")

        return handler

    def test_default_end_of_day_stop_time_allows_messages(self):
        calls = []
        handler = self._handler(calls)

        with patch(
            "common.time_check.config.conf",
            return_value={"chat_time_module": True},
        ):
            handler(object())

        self.assertEqual(calls, ["handled"])

    def test_service_hours_follow_the_configured_timezone(self):
        calls = []
        handler = self._handler(calls)
        settings = {"chat_time_module": True, "timezone": "Asia/Shanghai",
                    "chat_start_time": "09:00", "chat_stop_time": "17:00"}
        with patch("common.time_check.config.conf", return_value=settings), patch("common.timezone.datetime") as clock:
            clock.now.return_value = datetime(2026, 12, 25, 2, 0, tzinfo=timezone.utc)
            handler(object())
            self.assertEqual(calls, ["handled"])
            clock.now.return_value = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)
            handler(object())
            self.assertEqual(calls, ["handled"])

    def test_non_string_service_hours_are_rejected_without_dispatch(self):
        for key, value in (("chat_start_time", None), ("chat_stop_time", 1800)):
            with self.subTest(key=key):
                settings = Config({"chat_time_module": True, key: value})
                calls = []
                with patch("common.time_check.config.conf", return_value=settings):
                    self._handler(calls)(object())
                self.assertEqual(calls, [])

    def test_invalid_24th_hour_stop_time_is_rejected_without_crashing(self):
        calls = []
        handler = self._handler(calls)

        with patch(
            "common.time_check.config.conf",
            return_value={
                "chat_time_module": True,
                "chat_start_time": "00:00",
                "chat_stop_time": "24:01",
            },
        ):
            handler(object())

        self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
