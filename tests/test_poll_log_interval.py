"""Only actual, consecutive venue polls should report a start interval."""
from datetime import datetime
import unittest
from unittest.mock import Mock, patch

from diagnostics import poll_interval_ms
import test_gui as fixture


class PollLogIntervalTests(unittest.TestCase):
    setUp = fixture.WindowTests.setUp
    tearDown = fixture.WindowTests.tearDown

    def test_interval_scope_and_reset(self):
        a = self.app
        fixture.WindowTests.sync_worker(self)
        a.monitoring = True
        a.advance = Mock()
        a.client.STADIUM, a.client.VENUE = 13, 11
        captured = []

        def read():
            captured.append(poll_interval_ms.get())
            return []

        a.client.query.side_effect = read
        moment = datetime.fromisoformat("2026-12-18T12:00:00+08:00")
        with patch.object(a.features, "current_time", return_value=moment):
            for i in range(4):
                if i == 2:
                    a.client.VENUE = 8
                if i == 3:
                    a.generation += 1
                with patch.object(fixture.gui.time, "monotonic", return_value=100 + i * 5.25):
                    a.poll()
                self.assertIsNone(poll_interval_ms.get())
        self.assertEqual(captured, [None, 5250, None, None])
