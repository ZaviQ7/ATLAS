import os
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch, Mock
import miami as m


class Recorder(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = patch.object(m, "ROOT", Path(tmp.name))
        root.start()
        self.addCleanup(root.stop)

    def test_pause(self):
        with patch("shutil.disk_usage", return_value=Mock(free=m.RESERVE)):
            with self.assertRaises(RuntimeError):
                m.collect()
        self.assertFalse(list(m.ROOT.iterdir()))

    def test_cap(self):
        path = m.ROOT / "day-001.gz"
        m.save(path, [1])
        with self.assertRaises(RuntimeError):
            m.save(path, os.urandom(m.CAP).hex())
        self.assertEqual(m.load(path), [1])

    def test_rollover(self):
        with patch.object(m, "datetime") as clock, patch.object(m, "snapshot") as snap:
            snap.side_effect = lambda r: r["samples"].append([1, 2, 3])
            with patch.object(m, "settle"), patch("builtins.print"):
                for i in range(125):
                    clock.now.return_value = datetime(2026, 1, 1) + timedelta(days=i)
                    m.collect()
        self.assertEqual(len(list(m.records())), 120)
        self.assertEqual(min(r["day"] for _, r in m.records()), "2026-01-06")

    def test_signal_and_settlement(self):
        now = datetime(2026, 12, 21, 12, tzinfo=m.ET).timestamp()
        r = dict(day="2026-12-21", event="test", contracts={}, samples=[])
        wx = dict(icaoId="KMIA", obsTime=now-6000, temp=25)
        row = dict(status="active", ticker="x", strike_type="between", cap_strike=75,
                   rules_primary="", rules_secondary="", yes_bid_dollars=".10",
                   yes_ask_dollars=".12", yes_bid_size_fp="3", yes_ask_size_fp="2")
        with patch.object(m, "get", return_value=[wx]), patch.object(m, "markets", return_value=[row]), patch("time.time", return_value=now):
            m.snapshot(r)
            self.assertNotIn("paper", r)
            wx["obsTime"] = now
            m.snapshot(r)
            self.assertEqual(r["paper"][2], .93)
            row.update(status="finalized", result="no")
            path = m.ROOT / "day-000.gz"
            m.save(path, r)
            m.settle("2026-12-22")
            self.assertEqual(m.load(path)["results"]["x"], "no")
