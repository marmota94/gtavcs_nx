from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from switch_m10_session import cadence, check, profile, route


class RouteReportTests(unittest.TestCase):
    def test_sampler_separates_waits_and_allocator_samples_from_game_code(self):
        with TemporaryDirectory() as directory:
            evidence = Path(directory)
            (evidence / "busy").mkdir()
            (evidence / "busy/samples.txt").write_text(
                "# anchor 1000\n1 1010 1010 t4\n2 1020 1010 t4\n3 1030 1010 t4\n4 1040 1010 t4\n")
            symbols = [(i * 16, 16, n) for i, n in enumerate(
                ["gtavcs_sampler_start", "svcWaitProcessWideKeyAtomic", "_free_r", "svcArbitrateLock", "FUN_123"])]
            with patch("switch_m10_session.elf_symbols", return_value=symbols), patch("builtins.print"):
                profile(SimpleNamespace(evidence=evidence), "busy", None, 5)
            report = (evidence / "busy-profile.txt").read_text()
            for line in ("10.0%  wait / sleep", "20.0%  allocator", "30.0%  mutex / arbitration", "40.0%  generated game code"):
                self.assertIn(line, report)

    def test_cadence_rejects_guest_stall_even_with_audio(self):
        with TemporaryDirectory() as directory:
            evidence = Path(directory)
            session = SimpleNamespace(evidence=evidence, say=lambda line: None)
            source = evidence / "timed-results.txt"
            report = evidence / "timed-cadence.txt"
            for middle, expected in ((250, True), (0, False)):
                with self.subTest(middle=middle):
                    source.write_text(
                        "progress t=10.000 host_frames=600 game_frames=0 audio_frames=0\n"
                        f"progress t=20.000 host_frames=1200 game_frames={middle} audio_frames=480000\n"
                        "progress t=30.000 host_frames=1800 game_frames=500 audio_frames=960000\n"
                        'command t=10.000 at=10 command="gameinfo" status=ok reply="ok | game time 0.0 s"\n'
                        'command t=20.000 at=20 command="gameinfo" status=ok reply="ok | game time 10.0 s"\n'
                        'command t=30.000 at=30 command="gameinfo" status=ok reply="ok | game time 20.0 s"\n'
                    )
                    self.assertEqual(cadence(session, "timed", 10, 30), expected)
                    self.assertIn("SDL stereo frames pulled per second: 48000", report.read_text())
            self.assertFalse(cadence(session, "timed", 21, 30))

    def test_window_and_counter_reporting(self):
        with TemporaryDirectory() as directory:
            evidence = Path(directory)
            run = evidence / "busy"
            run.mkdir()
            (run / "perf.csv").write_text(
                "t_s,frame_ms,underruns\n89.99,30,9\n90.02,30,1\n90.07,50,2\n90.105,35,0\n90.135,30,0\n"
            )
            (evidence / "crash-before-busy.txt").write_text("older\n")
            (evidence / "crash-after-busy.txt").write_text("older\nnew\n")
            (evidence / "busy-gtavcs.log").write_text(
                "[render-worker] 256 items/s, 22.0 frames/s, post waits 2 (7.1 ms/s); fences (waited): "
                "read 3 (2), fence wait 12.0 ms/s; GS stage drains 4 (3 waited, 10.0 ms/s)\n"
                "[stream] 2 reads, 1.0 MB, 2.5 ms reading (last 5 s)\n"
                "[stream] 3 reads, 0.5 MB, 1.5 ms reading (last 5 s)\n"
                "[rsl-world] memory: recordings hold 12.0 MB (limit 128 MB); dropped 42\n"
                "[gs-hw] textures waiting for the creation budget: 4 (8 deferred, 3 draws left out so far)\n"
                "[gs-hw] textures waiting for the creation budget: 1 (9 deferred, 7 draws left out so far)\n"
            )
            session = SimpleNamespace(evidence=evidence, say=lambda line: None)
            report = evidence / "busy-route.txt"
            self.assertTrue(route(session, "busy", 90, 90.11))
            text = report.read_text()
            self.assertIn("30 fps budget (33.33 ms): 2/3 frames over budget, longest consecutive interval 85 ms", text)
            self.assertIn("audio underruns in the window: 3", text)
            self.assertIn("new crash reports: 1", text)
            self.assertIn("5 reads, 1.5 MiB, 4.0 ms reader time", text)
            self.assertIn("worker GS drain waits (1 whole-run intervals): median 10.0, peak 10.0 ms/s", text)
            self.assertIn("RSL cache (last of 1 reports): recordings hold 12.0 MB", text)
            self.assertIn("max sampled queue 4, last counters 9 deferred / 7 draws skipped", text)
            self.assertFalse(route(session, "busy", 90, 390))
            self.assertIn("incomplete measurement window", report.read_text())

    def test_combined_check_requires_every_stage(self):
        cases = (
            ("complete", True, (True, True, True), 15, True, 3, True),
            ("offline", False, (), 15, True, 0, False),
            ("incomplete window", True, (True,), 15, False, 1, False),
            ("missing texture refusals", True, (True,), 14, True, 1, False),
            ("missing save cut", True, (True, False), 15, True, 2, False),
            ("missing recovered save", True, (True, True, True), 15, True, 3, False),
        )
        for name, online, launches, faults, window, count, expected in cases:
            with self.subTest(name), TemporaryDirectory() as directory:
                evidence = Path(directory)
                session = SimpleNamespace(evidence=evidence, say=lambda line: None)
                (evidence / "check-route-test-gtavcs.log").write_text("[fault] texture\n" * faults)
                (evidence / "check-route-test-route.txt").touch()
                if name == "complete":
                    (evidence / "userdata-after-check-saveafter-test.txt").write_text(
                        "/switch/gtavcs_nx/gamefolder/userdata/tests/m10-fault-save/mc0/"
                        "BASLUS-21590GTA40001/1 Fort Baxter\t98304\n"
                    )
                with (
                    patch("switch_m10_session.wait_ftp", return_value=online),
                    patch("switch_m10_session.m06.game", side_effect=launches) as game,
                    patch("switch_m10_session.route", return_value=window),
                    patch("builtins.print"),
                ):
                    self.assertEqual(check(session, "test"), expected)
                    self.assertEqual(game.call_count, count)
                    if count >= 2:
                        self.assertEqual(game.call_args_list[1].kwargs["expect_failure"], "[fault] save cut")
