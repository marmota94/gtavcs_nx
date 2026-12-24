import contextlib
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import switch_m10_matrix as matrix


class HandheldMatrixTests(unittest.TestCase):
    def test_missing_crash_folder_needs_readable_parent(self):
        nx = matrix.m10.m04
        with tempfile.TemporaryDirectory() as tmp, patch.object(nx, "connect"), patch.object(nx, "listing") as listing:
            session = SimpleNamespace(evidence=Path(tmp), say=lambda _: None)
            folder = "drwx------ 1 user group 0 Jan 1 12:00 "
            listing.side_effect = [matrix.ftplib.error_temp("450 No such file or directory"), [folder + "contents"]]
            self.assertEqual(nx.crash_list(session, "before"), set())
            for parent in (None, [], [folder + "crash_reports"]):
                listing.side_effect = [None, parent]
                with self.assertRaises(OSError):
                    nx.crash_list(session, "after")
            self.assertFalse((Path(tmp) / "after").exists())

    def test_unranked_probe_never_relaxes_matrix_or_route_validation(self):
        with self.assertRaisesRegex(ValueError, "single unranked probe"):
            matrix.run(None, None, "seed", 2, no_clock_log=True)
        with tempfile.TemporaryDirectory() as tmp, patch.object(matrix, "assess") as assess:
            root = Path(tmp)
            plan = dict(nro_sha256={"matrix-game.nro": "old"}, route_sha256=matrix.digest(matrix.ROUTE),
                        probe="null-control")
            (root / "session-plan.json").write_text(json.dumps(plan))
            task = dict(probe="null-control", label="null-control", clock="unverified")
            (root / "runs.json").write_text(json.dumps([task]))
            (root / "null-control.cfg").write_text(matrix.config("p", "null", "360p", "null-control"))
            assess.return_value = dict(reasons="stock clocks unverified")
            matrix.check_reuse(root, plan, root, "null-sample", True)
            updated = dict(plan, nro_sha256={"matrix-game.nro": "new"})
            matrix.check_reuse(root, updated, root, "null-control", True)
            with self.assertRaisesRegex(ValueError, "different NROs"):
                matrix.check_reuse(root, updated, root, "null-sample", True)
            with self.assertRaises(ValueError):
                matrix.check_reuse(root, plan, root, "null-sample")
            assess.return_value = dict(reasons="stock clocks unverified; cruise did not advance")
            with self.assertRaises(ValueError):
                matrix.check_reuse(root, plan, root, "null-sample", True)

    def test_540p_probe_requires_scaled_frame_and_default_effects(self):
        cfg = matrix.config("p", "deko3d", "540p", "540p")
        for setting in ("PS2X_HW_FRAME=960x540", "PS2X_HW_SCALE=0", "VCS_FPS=60", "PS2X_HW_POSTFX=bc",
                        "PS2X_HW_RT_LOG=1", "PS2X_CAPTURE_SIZE=1280x720"):
            self.assertIn("env " + setting, cfg.splitlines())
        task = dict(probe="540p", label="540p", backend="deko3d")
        log = "".join(f"[core] {line}\n" for line in cfg.splitlines() if line.startswith("env "))
        log += "[core] post effects native: bc (default)\n"
        results = ('operation_mode=handheld\n'
                   'command t=175.1 at=175 command="cruise status" status=ok reply="ok 1 0 2200 5736 30"\n'
                   'command t=175.1 at=175 command="gameinfo" status=ok reply="state driving '
                   'mode 18 behind vehicle area 0 (outdoors)"\n')
        with self.assertRaisesRegex(ValueError, "frame target"):
            matrix.check_probe(Path("."), task, log, results)
        log += "[gs-hw] target fbp 140: 640x448 PS2 pixels, 960x540 texels (scale 1.50 x 1.21, 1 samples) - frame\n"
        with patch.object(matrix, "valid_picture", return_value=True):
            matrix.check_probe(Path("."), task, log, results)

    def test_probe_pair_differs_only_by_sampler_and_preserves_both_effect_axes(self):
        off = matrix.config("p", "null", "360p", "null-control").splitlines()
        on = matrix.config("p", "null", "360p", "null-sample").splitlines()
        self.assertEqual(off, [line for line in on if not line.startswith("env VCS_NX_SAMPLE_")])
        self.assertIn("env VCS_NX_SAMPLE_THREAD=4,6", on)
        self.assertIn("env VCS_NX_SAMPLE_OUT=userdata/tests/p/samples.txt", on)
        self.assertIn("env PS2X_RENDER_THREAD_LOG=1", off)
        for effect in ("bc", "b", "c", "0"):
            cfg = matrix.config("p", "deko3d", "360p", effect)
            self.assertIn(f"env PS2X_HW_POSTFX={effect}\n", cfg)
            self.assertIn("at 163 cruise start userdata/tests/p/city.txt 0 loop from 2200", cfg)
            self.assertIn("at 175 screenshot userdata/tests/p/scene.png", cfg)
            self.assertNotIn("HW_DUMP", cfg)
        trace = matrix.config("p", "deko3d", "360p", "bc", 4000)
        self.assertIn("env PS2X_HW_DUMP=4000\n", trace)
        self.assertIn("env PS2X_HW_DUMP_STEPS=1", trace)

    def test_deadline_trial_is_independent_of_stall_logging(self):
        control = matrix.config("p", "null", "360p", "null-control").splitlines()
        deadline = matrix.config("p", "null", "360p", "null-deadline").splitlines()
        deadline.remove("env PS2X_HOST_PACED=0")
        self.assertEqual(deadline, control)
        stalls = matrix.config("p", "null", "360p", "null-stalls").splitlines()
        self.assertEqual([s for s in stalls if s.startswith("env PS2X_WAIT_LOG=")], ["env PS2X_WAIT_LOG=12"])
        self.assertIn("env VCS_NATIVE_INFLATE_LOG=1", stalls)
        self.assertIn("env VCS_RSL_SLOW_LOG=1", stalls)
        self.assertIn("env VCS_TIMING_LOG=1", stalls)
        self.assertFalse(any("PS2X_HOST_PACED" in s or "VCS_NX_SAMPLE" in s for s in stalls))
        self.assertEqual([s for s in control if not s.startswith("env ")],
                         [s for s in stalls if not s.startswith("env ")])

    def test_unreadable_sd_and_changed_config_never_overwrite_original(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(matrix.m10.m04, "connect"), \
                patch.object(matrix.m10.m04, "listing", return_value=None), patch.object(matrix.m10.m04, "put") as put:
            session = SimpleNamespace(evidence=Path(tmp))
            backup = Path(tmp) / "original-nxrun.cfg"
            backup.write_bytes(b"original")
            launch = Path(tmp) / "probe.cfg"
            launch.write_bytes(b"probe")
            with self.assertRaises(OSError):
                matrix.restore_config(session, launch)
            with patch.object(matrix, "current_config", return_value=b"changed"), self.assertRaises(ValueError):
                matrix.restore_config(session, launch)
            put.assert_not_called()
            self.assertEqual(backup.read_bytes(), b"original")

    def test_sd_failure_stops_matrix_and_retains_failed_launch(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.ExitStack() as stack:
            root = Path(tmp)
            evidence = root / "results"
            (root / "city.txt").write_bytes(b"route")
            hashes = {}
            for name in ("matrix-game.nro", "control-gl.nro", "deko3d-rhi.nro"):
                (root / name).write_bytes(b"test")
                hashes[name] = matrix.digest(root / name)
            (root / "plan.json").write_text(json.dumps(dict(variants=matrix.VARIANTS, window_seconds=[90, 160],
                route_sha256=matrix.digest(root / "city.txt"), nro_sha256=hashes)))
            stack.enter_context(patch.object(matrix.m10.m04, "Session", return_value=SimpleNamespace(
                evidence=evidence, say=lambda _: None)))
            evidence.mkdir()
            for owner, method, result in [(matrix.m10.m04, "preflight", True), (matrix, "get_seed", {}),
                    (matrix, "current_config", b"original"), (matrix, "stage_seed", None),
                    (matrix, "run_conformance", True), (matrix.m10, "wait_ftp", True), (matrix.m10.m04, "put", None)]:
                stack.enter_context(patch.object(owner, method, return_value=result))
            stack.enter_context(patch.object(matrix, "clock_capture", side_effect=[b"before", None]))
            game = stack.enter_context(patch.object(matrix.m10.m06, "game", side_effect=OSError("SD failed")))
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertFalse(matrix.run(root, evidence, "seed", 2))
            game.assert_called_once()
            self.assertFalse(json.loads((evidence / "runs.json").read_text())[0]["launch_ok"])
            self.assertEqual((evidence / "original-nxrun.cfg").read_bytes(), b"original")
            with self.assertRaises(ValueError):
                matrix.run(root, evidence, "seed", 2)

    def test_recovery_checks_identity_and_collects_only_missing_files_without_launch(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.ExitStack() as stack:
            root = Path(tmp)
            label = "null-360p-r1"
            task = dict(backend="null", label=label, variant="360p", round=1, rhi_ok=True, launch_ok=False)
            (root / "runs.json").write_text(json.dumps([task]))
            (root / "session-plan.json").write_text(json.dumps(
                {"original_config": None, "nro_sha256": {"matrix-game.nro": "expected"}}))
            (root / f"{label}.cfg").write_text("profile p\n")
            (root / f"{label}-gtavcs.log").write_text('profile="p"\n[shutdown] core, context, window and SDL closed\n')
            (root / f"{label}-results.txt").write_text('profile="p"\n')
            (root / f"{label}-before-clocks.csv").write_bytes(b"clock")
            (root / f"crash-before-{label}.txt").write_text("old\n")
            nx = matrix.m10.m04
            for owner, method, result in [(nx, "Session", SimpleNamespace(evidence=root)), (matrix, "current_config", None),
                    (matrix, "clock_capture", b"clock"), (matrix, "stock_samples", "stock"), (nx, "crash_list", {"old"}),
                    (matrix, "assess", {"reasons": ""}), (matrix.m10, "route", True),
                    (matrix.m10, "cadence", True), (matrix, "compare", [])]:
                stack.enter_context(patch.object(owner, method, return_value=result))
            launch = stack.enter_context(patch.object(nx, "nxlink"))
            fetch = stack.enter_context(patch.object(nx, "fetch", return_value=b"perf"))
            stack.enter_context(patch.object(nx, "remote_sha256", side_effect=["different", "expected"]))
            with self.assertRaises(ValueError):
                matrix.recover(root)
            fetch.assert_not_called()
            matrix.recover(root)
            fetch.assert_called_once()
            self.assertEqual(fetch.call_args.args[-1], root / label / "perf.csv")
            launch.assert_not_called()
            self.assertTrue(json.loads((root / "runs.json").read_text())[0]["launch_ok"])

    def test_null_probe_checks_thread_order_and_sample_integrity(self):
        markers = ["[render-worker] on:", "[render-worker] GS stage on:", "[threads] created t3:",
                   "[core] desktop watchdog", "[threads] created t4:", "[resources] running",
                   "[threads] created t5:", "[threads] created t6:", "[nxrun] wall", "[threads] created t7:"]
        log = "\n".join(markers + ["[core] env PS2X_HW_FRAME=640x360", "[core] env PS2X_HW_SCALE=0",
                                   "[core] env VCS_FPS=60", "post waits 0; GS stage drains 0"])
        with self.assertRaises(ValueError):
            matrix.check_workers(log.replace("t6:", "t8:"))
        matrix.check_workers(log.replace("[threads] created t6:\n[nxrun] wall", "[nxrun] wall\n[threads] created t6:"))
        with self.assertRaises(ValueError):
            matrix.check_workers(log.replace("[nxrun] wall", ""))
        task = dict(backend="null", label="null-stalls", probe="null-stalls")
        with self.assertRaisesRegex(ValueError, "settings"):
            matrix.check_probe(Path("."), task, log, "operation_mode=handheld")
        verbose = log + "\n" + "".join(f"[core] env {k}={v}\n" for k, v in matrix.NULL_DIAGNOSTICS["null-stalls"].items())
        with self.assertRaisesRegex(ValueError, "timing diagnostics"):
            matrix.check_probe(Path("."), task, verbose, "operation_mode=handheld")
        matrix.check_probe(Path("."), task, verbose + "[timing] WaitVBlank callers: 00317a50 x50\n", "operation_mode=handheld")
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "null-sample"
            folder.mkdir()
            task = dict(backend="null", label=folder.name, probe=folder.name)
            samples = folder / "samples.txt"
            header = "# threads 2 hz 500 from 95 to 155 samples 40 failed 0 dropped 0 anchor abc\n"
            samples.write_text(header + "20 a b t4\n20 c d t6\n")
            matrix.check_probe(Path(tmp), task, log, "operation_mode=handheld")
            samples.write_text(header + "20 a b t4\n")
            with self.assertRaises(ValueError):
                matrix.check_probe(Path(tmp), task, log, "operation_mode=handheld")

    def test_rounds_pair_the_same_workload_and_reverse_backend_order(self):
        tasks = matrix.tasks_for(2)
        self.assertEqual(len(tasks), 32)
        for variant in matrix.VARIANTS:
            pairs = [[task[1] for task in tasks if task[2:] == (variant, repeat)] for repeat in (1, 2)]
            self.assertEqual(pairs[0], list(reversed(pairs[1])))
        cfg = matrix.config("m10-fixture", "deko3d", "360p-cap30")
        for line in ("profile m10-fixture", "env VCS_RHI=deko3d", "env VCS_FPS=30", "env PS2X_HW_FRAME=640x360"):
            self.assertEqual(cfg.splitlines().count(line), 1)
        self.assertNotIn("env VCS_FPS=60", cfg)
        self.assertIn("cruise start userdata/tests/m10-fixture/city.txt 40 loop", cfg)
        low = matrix.config("m10-low", "deko3d", "270p")
        self.assertIn("env PS2X_HW_FRAME=480x270", low)
        null = matrix.config("m10-null", "null", "360p")
        self.assertIn("env PS2X_HW_FRAME=640x360", null)
        self.assertNotIn(" screenshot ", null)
        self.assertNotIn("VCS_NX_PRESENT_STATS", null)

    def test_stock_clock_sampling_ignores_rows_outside_the_route(self):
        header = b"timestamp,profile,cpu_hz,gpu_hz,mem_hz,cpu_real_hz,gpu_real_hz,mem_real_hz\n"
        start = b"1000000,handheld,1785000000,307200000,1600000000,1785000000,307200000,1600000000\n"
        stock = b"handheld,1020000000,307200000,1600000000,1025000000,307200000,1600000000\n"
        before = header + start
        after = before + b"".join(str(t).encode() + b"," + stock for t in range(1090000, 1160001, 10000))
        capture = "wall t=0.000 epoch_ms=1000000\n"
        self.assertEqual(matrix.stock_samples(before, after, capture), "stock")
        self.assertEqual(matrix.stock_samples(before, after.replace(b"1025000000", b"1785000000"), capture), "mixed/nonstock")
        self.assertEqual(matrix.stock_samples(before, after, ""), "unverified")
        gap = b"".join(line for line in after.splitlines(keepends=True) if not line.startswith(b"1120000,"))
        self.assertEqual(matrix.stock_samples(before, gap, capture), "unverified")

    def test_ranking_requires_repeatability_and_reports_partial_runs(self):
        with tempfile.TemporaryDirectory() as tmp:
            evidence = Path(tmp)
            (evidence / "session-plan.json").write_text(json.dumps({"rounds": 2, "launches": 26}))
            tasks = [dict(label=f"r{i}", round=i, variant="wide", backend="deko3d", reasons="",
                          fps=35, gs_update_fps=31, p95_ms=29, gs_update_p95_ms=32) for i in (1, 2)]
            with patch.object(matrix, "assess", side_effect=lambda _dir, task: task), contextlib.redirect_stdout(io.StringIO()):
                (evidence / "runs.json").write_text(json.dumps(tasks[:1]))
                matrix.compare(evidence)
                ranking = evidence / "matrix-ranking.txt"
                self.assertIn("No route has two comparable", ranking.read_text())
                (evidence / "runs.json").write_text(json.dumps(tasks))
                matrix.compare(evidence)
                self.assertIn("2/26 launches captured", ranking.read_text())
                self.assertIn("31.00 fps / 32.00 ms p95 (30 fps timing target met)", ranking.read_text())
                tasks[1]["gs_update_p95_ms"] = 40
                (evidence / "runs.json").write_text(json.dumps(tasks))
                matrix.compare(evidence)
                self.assertIn("31.00 fps / 40.00 ms p95", ranking.read_text())
                self.assertNotIn("30 fps timing target met", ranking.read_text())

    def test_null_control_reports_cpu_timing_without_screenshots_or_present_counts(self):
        with tempfile.TemporaryDirectory() as tmp:
            evidence = Path(tmp)
            (evidence / "session-plan.json").write_text(json.dumps({"rounds": 2, "launches": 32}))
            tasks = []
            for repeat in (1, 2):
                label = f"null-360p-r{repeat}"
                task = dict(label=label, round=repeat, variant="360p", backend="null", launch_ok=True,
                            rhi_ok=True, clock="stock")
                tasks.append(task)
                (evidence / f"{label}-gtavcs.log").write_text(
                    "[present] null on none (null renderer)\n[video] output 1280x720 on the 1920x1080 surface\n")
                (evidence / f"{label}-results.txt").write_text(
                    "".join(f'command t={t}.1 at={t} command="gameinfo" status=ok reply="state driving '
                            'mode 18 behind vehicle area 0 (outdoors)"\n' for t in range(90, 161, 10))
                    + 'command t=60.1 at=60 command="cruise status" status=ok reply="ok 1 0 100 5800 1"\n'
                    + 'command t=120.1 at=120 command="cruise status" status=ok reply="ok 1 0 1600 5800 2"\n')
                capture = evidence / label
                capture.mkdir()
                (capture / "perf.csv").write_text("t_s,frame_ms,game_ms,render_ms,host_ms,underruns\n"
                                                 "89.98,40,38,4,18,0\n89.98,0.01,0,0,0,0\n"
                                                 "90.02,40,38,4,18,0\n160.01,40,38,4,18,0\n")
            (evidence / "runs.json").write_text(json.dumps(tasks))
            with contextlib.redirect_stdout(io.StringIO()):
                reports = matrix.compare(evidence)
            self.assertTrue(all(not row["reasons"] and row["game_p95_ms"] == 38 for row in reports))
            self.assertIn("Both null runs missed the timing target", (evidence / "matrix-ranking.txt").read_text())
