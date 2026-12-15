# M10 — Stability, lifecycle and measured performance: task record

Branch `milestone/m10-stability-performance`, cut from main `f4f1c77` (M09 merged). The hardware runs below used
v0.2.3 (`ecf150e`). The branch now pins upstream v0.3.0 (`ec20ba4`). Its bounded RSL recordings cache supersedes
patch 0009. It withdraws a recording's confirmation before erasing it so queued draws can finish safely. For M10-07,
repeat the soak on v0.3.0 and record both heap measurements and the cache counters (`VCS_RSL_WORLD_LOG=1`).
Scope and hardware history are in [SCOPE_DECISIONS.md](SCOPE_DECISIONS.md) and [hardware/NOTES.md](hardware/NOTES.md).
The run setup, cold and warm procedure, and acceptance measurements are in [PERFORMANCE.md](PERFORMANCE.md).
Using the same SLUS-21590 disc, v0.3.0 regenerated all 10,386 EE files and the VU output byte for byte against
the earlier Switch generation. The overlay applies and reverses cleanly. The packed EE tests passed 273,039
native comparisons with the upstream variable-shift implementation. The Switch uses its existing controller
snapshot for the new prompt code and joins the prompt atlas worker when the core shuts down.

Offline readiness checks passed on 2026-12-15. The production run-config parser accepted all 26
tracked M10 configs and seven staged hardware variants. The run-config, host filesystem, input
chord and settings suites passed under ASan/UBSan and with optimization. The 37 tooling tests
include regression coverage for the fault-session verdict and the cadence progress report.

**Status: in progress. No task is ticked yet.** This file is the working record; it becomes the proof table when the
tasks close.

## What was built so far

| Piece | Where |
|---|---|
| The busy route (cruise over the city cells, 420 s, window 90-390 s) and its summary (fps, median / p95 / p99, slow intervals, stages, underruns, GPU, heap, stream reads and cache churn) | `tests/switch/m10-route.cfg`, `tools/switch_m10_session.py route` |
| Each thread's CPU share and core mask on every report; the run's conditions (operation / performance mode, program ID - sys-clk's profiles are per title) | `src/switch/thread_stack.c`, `src/switch/clocks.c` |
| A sampling profiler for the process's own threads (svcSetThreadActivity + svcGetThreadContext3; never the main thread) and its symbolizer against the run's ELF | `src/switch/sampler.c`, `tools/switch_m10_session.py profile` |
| GPU time per pass (timestamps), CPU time of the GL backend by kind of call | `src/rhi/gl/rhi_gl.cpp` (`PS2X_GL_PASS_TIME`, `PS2X_GL_CPU_TIME`) |
| Trails drawn as recorded on the Switch (upstream's native trails cost ~16 ms of GPU a present at 16:9) | `src/core/core.cpp` (`PS2X_HW_POSTFX=bc` default) |
| Constant and vertex buffers through persistently mapped stream rings; released textures reused from a pool | `src/rhi/gl/rhi_gl.cpp` (`PS2X_GL_UBO_RING`, `PS2X_GL_VB_RING`, `PS2X_GL_TEX_RECYCLE`) |
| The VU0 natives through NEON helpers with the AVX path's rules (bit-identical: `vu0verify-docked`, 0 of ~2 million differ) | patch 0015 |
| Injected faults: reads, texture creation, a save cut like a power cut | `src/vfs/folder_disc.cpp`, `src/rhi/gl/rhi_gl.cpp`, `src/switch/open_audit.c` (`VCS_NX_FAULT_*`) |
| Runs: soak, lifecycle, faults | `tests/switch/m10-*.cfg` |
| Builds on one core | `tools/build_game.py --jobs`, `NX_BUILD_JOBS` |

## The busy route, docked, at stock clocks

| Run | NRO | Game fps | Median / p95 | Game thread | Main thread (GL) |
|---|---|---|---|---|---|
| route-docked-1 | af1a582d (M09) | 7.7 | 104.7 / 443.9 ms | 37.4 ms | 80.7 (78.9) ms |
| route-docked-2 | 73de4f16 (trails recorded) | 7.9 | 79.6 / 377.1 ms | 43.9 ms | 51.2 (44.3) ms |
| route-docked-3 | ff184544 (+ rings, NEON) | 10.9 | 49.9 / 279.5 ms | 35.9 ms | 23.5 (12.6) ms |
| route-docked-4 | 4dfc629b (+ texture pool) | 14.2 | 43.7 / 196.9 ms | 34.4 ms | 24.0 (14.3) ms |

The first v0.3.0 rerun completed in handheld mode. See
[the hardware record](hardware/performance-v030.md) for the capture and its limits.

## Tasks

| Task | Status |
|---|---|
| M10-01 | Cold-profile and preserved-profile warm relaunch procedures documented and exercised at stock handheld clocks. The old dock clock reference is 1020 / 768 / 1600 MHz (`clocks-docked`). The current candidate's docked conditions remain unverified. |
| M10-02 | Candidate captures contain native stream read counts, volumes and times and RSL cache churn alongside CPU, GPU, heap and audio counters. The route report sums underrun deltas in the measurement window. A measured instrumentation-on/off cost remains open. |
| M10-03 | The matched stock handheld control confirmed the creation budget reduced the worst texture work in a slow host frame from 1,099 ms to 14 ms and game-frame p95 from 381.1 ms to 308.8 ms. Host RHI conformance passed (127/127 images, 91 byte-identical to software Vulkan). Visual recovery between stills and the deletion budget's independent effect remain open. |
| M10-04 | Stock handheld cold/warm reached 9.1 / 9.3 game fps with 385.4 / 375.4 ms p95. Historical docked result is 14.2 game fps, 43.7 ms median and 196.9 ms p95 (`route-docked-4`). The original `route-docked-5` label has no archived result. Docked hardware is unavailable and the lowered docked target is open. |
| M10-05 | Separate handheld probes confirmed 1280×720 and 1920×1080 internal rendering from the GS pass sizes. Output stayed 1280×720. The 15.0 / 10.1 game fps samples cover launch scenes. The seeded outdoor retry had no readable logs after the SD I/O error, so the outdoor measurements remain open. |
| M10-06 | The standing precheck reached 24.97 game flips/s with near-real-time guest time. The seeded `Hose the Hoes` retry measured 1.209–1.240 countdown units per guest second and captured non-silent Switch A/V. It ran at 18.25–21.97 flips/s under the three caps. The matrix still needs the requested achieved rates and audible timing checks at those rates. |
| M10-07 | Historical `soak30-docked-5` completed 1,920 s with driving and five interior visits. The v0.3.0 docked soak still needs continuous gameplay, combat and mission evidence alongside heap and RSL cache samples. |
| M10-08 | `m10-lifecycle.cfg` schedules the docked lifecycle run. Closing the task requires physical dock, sleep and controller transitions under load. |
| M10-09 | The synthetic folder disc passes three failed reads followed by byte-identical recovery, and four failed reads followed by a zero-filled buffer and a named error, in ASan/UBSan and optimized builds. The unattended hardware check now requires the expected texture refusals, save-cut exit and a complete-size slot 1 after recovery. Candidate hardware faults and reopening the recovered save remain open. |
| M10-10 | The direct clock read was removed, sampling skips the main thread and the SDL audio close is bounded. The latest relevant hardware regressions and sustained texture and memory issues remain open. |
| M10-11 | Handheld stock route peak heap in use was 896.1 MiB cold and 918.7 MiB warm. The v0.3.0 docked soak must establish memory headroom, temperature and clocks. |
| M10-12 | PERFORMANCE.md and the hardware record describe the procedures and exact builds exercised. The final acceptance matrix depends on the remaining hardware results. |
| M10-13 | Candidate docked output, repeated transitions, beta gameplay, audio sync and developer-menu layout still need hardware captures. |
