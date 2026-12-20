import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import switch_m10_matrix as matrix


class HandheldMatrixTests(unittest.TestCase):
    def test_rounds_pair_the_same_workload_and_reverse_backend_order(self):
        tasks = matrix.tasks_for(2)
        self.assertEqual(len(tasks), 26)
        for variant in matrix.VARIANTS:
            pairs = [[task[1] for task in tasks if task[2:] == (variant, repeat)] for repeat in (1, 2)]
            self.assertEqual(pairs[0], list(reversed(pairs[1])))
        cfg = matrix.config("m10-fixture", "deko3d", "360p-cap30")
        for line in ("profile m10-fixture", "env VCS_RHI=deko3d", "env VCS_FPS=30", "env PS2X_HW_FRAME=640x360"):
            self.assertEqual(cfg.splitlines().count(line), 1)
        self.assertNotIn("env VCS_FPS=60", cfg)
        self.assertIn("cruise start userdata/tests/m10-fixture/city.txt 40 loop", cfg)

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
