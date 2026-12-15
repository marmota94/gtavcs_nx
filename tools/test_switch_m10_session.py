from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from switch_m10_session import route


class RouteReportTests(unittest.TestCase):
    def test_window_and_counter_reporting(self):
        with TemporaryDirectory() as directory:
            evidence = Path(directory)
            run = evidence / "busy"
            run.mkdir()
            (run / "perf.csv").write_text(
                "t_s,frame_ms,underruns\n89.99,30,9\n90.02,30,1\n90.07,50,2\n90.10,30,0\n"
            )
            (evidence / "crash-before-busy.txt").write_text("older\n")
            (evidence / "crash-after-busy.txt").write_text("older\nnew\n")
            (evidence / "busy-gtavcs.log").write_text(
                "[stream] 2 reads, 1.0 MB, 2.5 ms reading (last 5 s)\n"
                "[stream] 3 reads, 0.5 MB, 1.5 ms reading (last 5 s)\n"
                "[rsl-world] memory: recordings hold 12.0 MB (limit 128 MB); dropped 42\n"
                "[gs-hw] textures waiting for the creation budget: 4 (8 deferred, 3 draws left out so far)\n"
                "[gs-hw] textures waiting for the creation budget: 1 (9 deferred, 7 draws left out so far)\n"
            )
            session = SimpleNamespace(evidence=evidence, say=lambda line: None)
            report = evidence / "busy-route.txt"
            self.assertTrue(route(session, "busy", 90, 90.08))
            text = report.read_text()
            self.assertIn("audio underruns in the window: 3", text)
            self.assertIn("new crash reports: 1", text)
            self.assertIn("5 reads, 1.5 MiB, 4.0 ms reader time", text)
            self.assertIn("RSL cache (last of 1 reports): recordings hold 12.0 MB", text)
            self.assertIn("max sampled queue 4, last counters 9 deferred / 7 draws skipped", text)
            self.assertFalse(route(session, "busy", 90, 390))
            self.assertIn("incomplete measurement window", report.read_text())
