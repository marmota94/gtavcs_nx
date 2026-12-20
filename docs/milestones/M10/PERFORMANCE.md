# M10 performance procedure

## Busy route at stock clocks

Use the supported SLUS-21590 folder disc, the original dock and AC supply, full application memory,
auto-sleep disabled and the same TV mode across launches. Keep the same NRO, SD card and game tree for
each comparison. Record the NRO SHA-256 and build manifest, console model, HOS and libnx from the boot
log, CFW version, operation mode, program ID and docked clock settings. The measured stock dock
reference was 1020 MHz CPU, 768 MHz GPU and 1600 MHz EMC. For each rerun, keep the docked sys-clk settings
and any temporary overrides with the evidence. The current NRO reports operation/performance mode and
program ID. The earlier direct clock read was removed after a console crash.

When sys-clk is available, record its `context.csv` at a 10 s interval. If the launcher title has
a clock profile, temporarily suspend that profile and verify that clocks reset before starting the
route. Keep the pre-run and post-run CSV snapshots and restore the original configuration after
testing. Record the charger state reported in the profile column. [sys-clk configuration reference](https://github.com/retronx-team/sys-clk#config)

- **Cold profile**. Start with a fresh isolated test profile. The launch command below clears only
  `userdata/tests/m10-route`. A first launch after a console restart also gives a reproducible
  cold-boot case. Record whether the console was restarted. SD controller caches are unmeasured.
- **Warm relaunch**. Immediately after the cold run returns to Sphaira, rerun the same config with
  `--keep-card`. Keep the test profile and cached files. The game process, GL objects and in-memory
  RSL cache start afresh. For in-process warming, compare successive complete laps within a launch
  using the cruise distance markers and describe the windows separately.

The rig skips the opening, enters the car at Fort Baxter and starts the ~5.7 km looping route at 44 s.
Leave the controller idle. Confirm the car moves on the intended route and the script stays outdoors
through the measured interval. Use 90–390 s of `perf.csv` for both launches. The rig's timestamps and
the frame CSV use separate origins. Check both before attributing an interval to a scene or event.
The pinned settings are 16:9, 1x internal, 1920×1080 docked output and independent timing with a 60 fps cap.

```bash
export NX_HOST=192.168.1.107
export NX_NRO=/absolute/path/to/candidate/gtavcs.nro
evidence=build/evidence/M10/performance
python3 tools/switch_m10_session.py preflight "$evidence"
python3 tools/switch_m10_session.py game "$evidence" tests/switch/m10-route.cfg --label route-docked-5-cold
python3 tools/switch_m10_session.py game "$evidence" tests/switch/m10-route.cfg --label route-docked-5-warm --keep-card
python3 tools/switch_m10_session.py route "$evidence" route-docked-5-cold
python3 tools/switch_m10_session.py route "$evidence" route-docked-5-warm
```

Use unique evidence labels. Keep the two raw captures, including config and settings, privately.
Record game-frame rate, median/p95/p99 and longest consecutive interval above 40 ms. A completed
GPU query is a timing sample, and multiple host presents may reuse a game frame. Record the metric
explicitly when setting the lowered target. Use the measured candidate baseline and a repeat on the
same settings to check it. Keep the earlier 14.2 game fps / 43.7 ms median / 196.9 ms p95 in its
historical row. The 25+ presented-gameplay-FPS goal remains M16-05.

## Streaming and texture stalls

The route enables the existing `VCS_STREAM_LOG` reports for native disc reads, MiB and reader elapsed
time (nominally 5 s, emitted on the next request). These intervals can include boot and omit a trailing
partial interval. Reader elapsed time includes SD service time. The RSL reports under `VCS_RSL_WORLD_LOG`
show recordings and replays by kind about every 10 s, and cumulative evictions, re-recordings and retained
memory. Keep the interval reports to see churn over repeated laps. Use the render worker/GS timings in
`[nxrun] perf` and the per-frame texture creation, decoding and upload columns in `perf.csv`.
Sum the per-frame audio underruns over the measured window.

For the texture comparison, copy the same route config under `build/` and enable `PS2X_GL_SPIKE_MS=100`.
Run in the same profile state with the candidate defaults and with `PS2X_HW_TEX_BUDGET_MS=0` for the
creation control. The deletion budget stays active in both current runs. Compare deletion against the
archived pre-fix trace, with its older build identified. Compare game-frame tails, create/delete time
in `[rhi-spike]`, last deferred/skipped-draw counts and screenshots at matching positions. Check that the
queue drains, the geometry and HUD recover after streaming, and the run exits cleanly. Confirm the
instrumentation cost with the same route and settings with the streaming/cache logs disabled if reporting
an overhead figure. Use the host RHI conformance checks for numeric regression coverage.

Use `tests/switch/m10-seeded-route.cfg` if the opening mission reaches different scenes across
launches. Give each variant its own profile and matching output paths, copy the same post–first
mission test card into each profile's `mc0`, and launch with `--keep-card`. The rig primes the
exterior, spawns the car at 48–50 s, and starts the cruise at 58 s. Verify outdoor driving throughout
the 90–160 s sample. For the instrumentation control, remove only the `VCS_STREAM_LOG` and
`VCS_RSL_WORLD_LOG` lines from the copy.

## Investigating 30 fps

Thirty new gameplay frames per second requires an average interval of 33.33 ms or less. Also report
p95 and the longest spell of consecutive intervals over 33.33 ms. The seeded stock-clock handheld
control with the creation budget reached 10.7 game frames/s, with 32.0 ms median / 42.2 ms p95 in
`game_ms` and 54.8 ms median / 88.4 ms p95 in `host_ms`. About 40% of game-thread samples and 66%
of host samples were above 33.33 ms. The stages overlap. Their timings cannot be added or subtracted
to predict the new frame rate. See [the handheld comparison](hardware/performance-v030.md#texture-creation-budget-comparison-2026-12-15).

The archived `route-prof6-docked` averaged 20.0 game frames/s over 90–390 s, but the 90 s and 150 s
checkpoints still showed the scripted camera in interior area 2. The car's movement alone did not
establish that this was the same rendered workload as the outdoor route.

On the Linux host, the OpenGL change to reuse an already bound uniform-buffer slot reduced indexed
range bindings from 340,080 to 100,080 in 120 synthetic batches of 1,000 submissions. The median of
nine paired runs went from 110 to 65 µs per batch on Intel Mesa iris. All 127 conformance images were
byte-identical to the previous OpenGL output, with and without the uniform ring. This measures CPU API
submission on the host. The Switch gain is unmeasured.

A separate tight texture-upload experiment combined allocation and initial upload. Host conformance
was clean, but Intel iris medians were 17.03 and 16.97 µs per texture in nine paired runs. That experiment
is excluded from the candidate. The Khronos spec defines the combined upload operation, while any gain
depends on the driver. [OpenGL 3.3 Core Specification](https://registry.khronos.org/OpenGL/specs/gl/glspec33.core.pdf#page=166)

Use identical seed cards and stock clocks with the same aspect ratio, output size and diagnostics
within each pair. Alternate the order and confirm the outdoor scene and route distance before using
the numbers. Use a separate profile and adjust its GPU, frame and capture paths when copying a config.

1. Start with the seeded 16:9 control at 1x and compare the previous NRO with the uniform-buffer
   binding change. Compare `gl_ms`, host-frame time, texture stalls and draw counts at matching locations.
   Keep the texture pool off. It crashed during three historical soaks.
2. On the faster build, compare 1x with `PS2X_HW_WIDE_SCALE=0`. This keeps the 16:9 camera and reduces
   the picture's target width to the original 640 pixels at 1x. If GPU time still exceeds the budget,
   test `PS2X_HW_SCALE=0` and `PS2X_HW_FRAME=640x360` in a separate copy. Check GPU pass sizes and the
   actual output to confirm the internal size and that the HUD remains usable. A separate 4:3 run can
   estimate how much the wider view adds to scene work.
3. Keep independent timing and compare `VCS_FPS=60` against `VCS_FPS=30` on the same settings. The
   60 cap uses host ticks and the 30 cap uses the game's deadline, so compare frame pacing and the
   guest clock on both. Use the 60 cap to measure headroom above 30. Leave `VCS_TIMESTEP` unset.
4. If GPU time still dominates, capture `PS2X_GL_PASS_TIME=1` in a separate profiling run. The prior
   docked standing comparison reduced GPU time from about 24 to 16 ms per present with
   `PS2X_HW_POSTFX=0` versus `bc`. Verify the effects on moving gameplay before using that setting.
   If game-thread time dominates, sample the game and GS workers in a separate pass and check for
   allocator contention. A matched `VCS_RHI=null` run can isolate the cost of the GL backend if the
   guest still drives the route.

Repeat the best 16:9 setting on the full 90–390 s route in both modes and then through the soak. Use
output capture or distinct presented-frame telemetry to confirm new gameplay frames reach the screen.
The game-frame CSV and the GL present count measure different parts of the pipeline. Keep the 1x run
for the milestone baseline and label any lower internal resolution in the results.

## Docked soak and memory

Launch `tests/switch/m10-soak30.cfg` at stock clocks with auto-sleep disabled. Verify at least
30 minutes of continuous gameplay from the first confirmed controllable frame, including combat,
mission activity and driving distances that advance again after each interior visit. Record the
ending time and clean exit. Retain the 10 s heap samples, frame and GPU CSVs and the sys-clk clock
and temperature capture. Compare `heap_in_use` with `heap_obtained` over time and report memory
headroom against the app heap capacity.

The soak logs native streaming reads and the v0.3.0 recordings cache. Track held memory, evictions,
re-recordings and sweep time alongside heap growth. Upstream v0.3.0 replaces patch 0009's time-based
pruning with a memory budget and a 120-chain recent-use guard, so the historical prune age is a
measurement of the old cache policy.

## Native internal resolution and cadence

For native-resolution gameplay attempts, derive two configs from the seeded route. Set `PS2X_HW_SCALE=0`,
`PS2X_GL_PASS_TIME=1` and respectively `PS2X_HW_FRAME=1280x720` and `PS2X_HW_FRAME=1920x1080`.
This tests both internal sizes on the docked output and holds presentation resolution constant.
Confirm the picture's GS targets and active drawing area in the pass/target logs. GS allocations can
be taller than the active 448-line region scaled to 720p or 1080p. The backbuffer size and screenshot
dimensions alone establish output size. Report frame-time tails, GPU time, peak heap, missing draws and
GL errors, with the last confirmed gameplay state if a run stalls or exits early.

For cadence, launch `tests/switch/m10-cadence.cfg` and repeat using copies with `VCS_FPS=30` and
`VCS_FPS=60` for the variable-rate case. Start each run from the same isolated mission state. Play a
repeatable movement segment and the same timed mission objective, logging wall-clock time at each
checkpoint and the mission countdown at two points. Compare elapsed guest time from `gameinfo` to wall
time, the mission timer and script progress to the same objective, and speech/music/effects cadence
and synchronization from an audio/video capture. Confirm the actual achieved pacing in the CSV before
counting a 25 or 30 fps test. A cap under load may yield a lower rate. Track underruns separately from
audible sync. Leave `VCS_TIMESTEP` unset and use the game's normal time step.

For a rig-launched timed mission, first load an isolated copy of the post–first mission save,
prime the exterior and check `gameinfo` for an advancing guest clock, outdoor play and no active
mission. The early-story card used in the first attempt left its opening mission active. Keep a
copy of the seed card for each cap and verify the intended mission phase before comparing timers.

Run `python3 tools/switch_m10_session.py cadence "$evidence" "$label" --from "$start" --to "$end"`
over each confirmed scene. The bounds use rig time. The report gives achieved game flips, elapsed
guest time and the SDL audio consumption rate. Use the matching `perf.csv` interval for per-frame
pacing and underruns. The report fails on a stopped clock or stalled game even if the audio device
keeps pulling buffers. The mission objective's timer readings and an A/V capture are separate
evidence for mission cadence and audible sync.
