# Handheld deko3d comparison

`VCS_RHI=deko3d` selects the Switch-native experimental renderer. It uses the existing GS and UI shader variants, compiled to DKSH with the pinned UAM. The RHI owns a single swapchain on the default libnx window. SDL handles controllers, events and audio. Dear ImGui uses the controller snapshot and HID touch. The deko3d path leaves SDL video uninitialized because the pinned Switch SDL driver requires EGL to create any window. Image and buffer storage is suballocated, dynamic uploads use reusable memory, and GPU fences protect memory reused across frames. OpenGL is the default.

The local `build/evidence/M10/handheld-bundle-30fps-r3/` contains three NROs and a checksum manifest.

| File | Use |
| --- | --- |
| `deko3d-rhi.nro` | Public conformance suite and 120 native swapchain presents before gameplay tests |
| `matrix-game.nro` | Private game candidate with OpenGL, deko3d and the null renderer |
| `control-gl.nro` | Private OpenGL build from `8999e9c`, run at the beginning and end to check for drift |

The private builds need the existing SLUS-21590 folder disc. The bundle contains no disc files or saves. Keep the NROs and gameplay captures local. The included reference contains synthetic Vulkan outputs for the 127 conformance images.

## Run the batch

Put the Switch in handheld mode with auto-sleep disabled and start Sphaira with full application memory, FTP and nxlink available. Use stock clocks for the launcher title, with sys-clk context logging at an interval of 10 seconds or less. The runner reads the clock log without changing the console profile. It uses the existing `m10-soldier-native-720p` post-Soldier test card by default. Pass `--seed-profile` with another isolated test profile if needed.

From the repo, set `NX_HOST` to the console's LAN address and run:

```bash
NX_HOST=192.168.1.107 python3 tools/switch_m10_matrix.py run \
  build/evidence/M10/handheld-bundle-30fps-r3 build/evidence/M10/handheld-run-01
```

The default batch runs the public test followed by 32 game launches. Allow at least 96 minutes of gameplay plus launch and transfer time. Keep the controls idle. Each launch uses a copy of the same seed and city route in a fresh test profile. The rig primes the exterior, spawns the car, starts cruise control, takes screenshots in the rendered runs and exits. It uses separate NRO paths on the SD card and restores the previous `nxrun.cfg`. If FTP drops before restoration, the evidence directory contains `original-nxrun.cfg` when the SD card had one. The game continues to write its normal `gtavcs.log` file, which the launcher collects after each run.

| Variant | Internal setting at 16:9 and 720p output |
| --- | --- |
| `wide` | 1× wide targets with the default 60 fps cap |
| `narrow` | 1× original-width targets with the 16:9 camera |
| `360p` | Explicit 640×360 internal frame |
| `360p-cap30` | 640×360 with the game's 30 fps cap |
| `360p-recorded` | 640×360 with recorded GS post-effects |
| `360p-fulltex` | 640×360 with the texture creation time budget disabled |
| `270p` | 480×270 internal frame to measure whether reducing pixel work below 360p helps |

Two rounds run both backends for each setting and reverse the order. Each run measures seconds 90–160 of outdoor gameplay. The two archived controls provide context for drift. The paired candidate runs additionally record host presents that consumed new GS batches. The batch requires outdoor progress, nonblank screenshots, stock clocks and clean launch, render and audio evidence for a candidate to rank. Read `matrix-results.csv`, `matrix-ranking.txt`, the conformance report and the per-run summaries. Inspect the outdoor screenshots for missing world geometry, HUD or post-effects before selecting a setting. A 30 fps timing result requires at least 30 game frames and 30 GS-updated presents per second with both p95 intervals at or below 33.33 ms, in both repeats. Panel capture can confirm how many distinct gameplay frames were actually shown.

Each round also runs the same 360p route with `VCS_RHI=null`. The screen is blank. Game, streaming and GS CPU work continue, while the RHI skips drawing the scene. The two null measurements appear below the playable ranking. If they also miss 30 fps, use `game_p95_ms`, `render_p95_ms` and `host_p95_ms` to decide where to profile next. These phases can overlap. The earlier handheld control recorded 42.2 ms p95 for the game thread alone. [Handheld performance procedure](PERFORMANCE.md#investigating-30-fps)

The ranking can be regenerated offline.

```bash
python3 tools/switch_m10_matrix.py compare build/evidence/M10/handheld-run-01
```

## Build and verification

The Switch cross-build uses the pinned deko3d 0.5.0 and UAM 1.1.0 packages. Use `python3 tools/build_game.py --jobs 1` for a fresh private candidate and `python3 tools/switch_m10_matrix.py prepare <new-directory>` to restage it against the archived OpenGL control and Vulkan reference. The runner has offline tests for launch ordering, stock clock filtering and ranking.

## First handheld session, 2026-12-21

The first conformance launch read back 127 images and exposed destination-alpha blend and MSAA differences. The pinned SDK wrote the RGB destination blend factor to the alpha register as well. The first fix also exposed the command writer's need for a spare word during blend command capture. With both fixes and explicit MSAA sample locations, `37e1002` passed **127/127 comparisons** against host Vulkan, with **101 byte-identical**, zero failed self-checks, and **120 swapchain presents**. The public NRO hash starts `e40af06d`.

The matching private NRO (`c863bd08`) ran the first OpenGL wide 1× case at stock handheld clocks with 1280×720 output. It measured 10.43 game frames/s, 65.93 ms median, and 332.99 ms p95. The game thread reached 43.13 ms p95. There were no audio underruns in the measured window. The first deko3d gameplay launch returned to Sphaira, after which the FTP server reported SD I/O errors on the game directory and `/config/sys-clk`. The deko3d game log, captures and frame timings could not be read, so the results do not establish which renderer is faster. The runner's conformance parser was corrected to use the final summary line. Raw captures are under the ignored `build/evidence/M10/handheld-2026-12-21-r3/`.

After SD access returned, the first deko3d gameplay capture was recovered. It exited cleanly, with 18.87 game frames/s, 45.39 ms median and 75.13 ms p95 at stock handheld clocks. The game thread reached 40.03 ms p95. There were zero audio underruns in the measurement window. The two deko3d screenshots show large bright color artifacts over the world. The settings and route were paired with OpenGL, and the car covered more of the route at the higher frame rate. The capture establishes the timing of this repeat and leaves visual acceptance open. A second conformance launch interrupted SD access again before gameplay resumed. The recovered comparison is in the ignored `build/evidence/M10/handheld-2026-12-21-combined/` directory.

The first 640×360 null-renderer control also exited cleanly. After another SD recovery, its stock-clock capture showed 24.94 game frames/s, 35.45 ms median, and 63.12 ms p95 with zero audio underruns. The game-thread, render-phase, and host p95 values were 40.03, 4.69, and 18.70 ms. This repeat missed the 30 fps timing target with scene drawing disabled. The SD access failure also occurred on this run; the logs and original configuration were recovered after Sphaira regained SD access.

The resumed batch captured two more deko3d driving cases at stock clocks. The 480×270 case reached **23.00 game frames/s** with **66.78 ms p95** and **40.12 ms game-thread p95**. It still showed large bright artifacts. The narrow 1× case reached 21.37 game frames/s with 68.44 ms p95. OpenGL at 640×360 with recorded effects reached 11.51 game frames/s with 283.99 ms p95. The matching deko3d run exited cleanly, but the player left the car and the cruise advanced only 84.8 m between checkpoints, so its timings do not enter the comparison. Sphaira then lost SD access after the first narrow OpenGL run. Nine launch records are saved, including the interrupted capture. The full matrix and the visual acceptance remain open.

The narrow OpenGL capture was recovered after SD access returned. At stock handheld clocks it measured 10.99 game frames/s, 56.64 ms median and 309.72 ms p95, with no underruns and a clean exit. Both narrow runs used the same private NRO and independently passed the route checks. SD access failed again after launching the 360p deko3d run with a 30 fps cap. The cap test has no recovered timing yet.

## Recovery and targeted profiling, 2026-12-22

The 30 fps cap capture was recovered. Its frames, presents, GPU log, game log, rig output and both PNGs match the FTP readback hashes in `handheld-2026-12-21-cap-resume/transcript.txt`. The recovered clock log covers the window at stock handheld clocks. The log records restoration of the original run config and the clock session records byte-for-byte restoration of sys-clk. The cap's effect remains unknown until the matched 60-cap run. The matrix still has 10 of 32 launches.

[Measurements and hardware resume procedure](hardware/handheld-2026-12-22.md) covers the null control, sampling, matched post-effects captures and SD recovery. Use those single launches before the full batch.

## Single 540p check, 2026-12-24

Use the existing `c863bd08` game build with deko3d, 960×540 internal, 1280×720 handheld output, default native bloom and copies, and the 60 fps cap to measure headroom. This one launch leaves the original 32-run plan unchanged. Use stock clocks and the same setup as above.

```bash
base=build/evidence/M10
NX_HOST=192.168.1.107 python3 tools/switch_m10_matrix.py run \
  "$base/handheld-bundle-30fps-r3" "$base/handheld-540p-2026-12-24/run1" \
  --probe 540p --reuse "$base/handheld-2026-12-21-combined"
```

The host checked the saved conformance results and the game config parser accepted the probe. FTP returned errno 113 before launch. No 540p timing was collected. On resume check the frame target scale (960/640 by 540/448), game and GS rates and p95 over 90–160 s in `matrix-results.csv`, and the three images under `screenshots/540p/`. A successful launch alone does not establish sustained 30 fps.

### 540p diagnostic result, 2026-12-24

On retry the Switch was reachable and the game folder and matching seed were readable. The SD had no sys-clk directory or clock log. A local diagnostic copy of the runner allowed one unranked launch without clock telemetry and checked the parent directory when Atmosphère's crash report folder was absent. The committed runner still requires the clock log. All 19 reports showed handheld mode, performance mode 0. Clock speeds remain unverified. No clock settings were changed.

Using the above probe at host commit `c4c592e` with the checksum-matched `c863bd08` game NRO, the test ran for 180 s at 1280×720 output. The 960×540 setting scales the visible 640×448 picture. All 35 frame-target reports showed a 960×617 allocation for the full 640×512 buffer. All seven timed checkpoints were driving outdoors with camera mode 18. Cruise distance advanced 1,828.5 m between the 90 and 160 s checkpoints.

| Window | Gameplay fps | Frame median / p95 | GS-updated presents/s / p95 | Game / wait / host p95 | Audio underruns |
|---|---:|---:|---:|---:|---:|
| 90–160 s | 12.16 | 72.78 / 138.26 ms | 15.97 / 86.16 ms | 38.39 / 100.01 / 83.93 ms | 0 |

799 of 851 frames exceeded 33.33 ms. The whole-run deko3d GPU median / p95 was 75.01 / 121.92 ms. Guest time advanced only 38.2 s in 60.0 wall seconds. The driving stills show cyan bands at 120 s and severe bright rectangular patches at 160 s. The game exited cleanly and the original run config was restored and verified by SHA-256. This misses the goal and cannot serve as a matched stock-clock comparison.

Private evidence is in `build/evidence/M10/handheld-540p-2026-12-24/run1/`, including `matrix-results.csv`, `540p-cadence.txt`, `540p-route.txt`, `screenshots/540p/` and the readback hashes in `transcript.txt`. The diagnostic launcher is beside the run directory. Use a new evidence directory for subsequent attempts.

### Unranked probes on a card without sys-clk

For one diagnostic on a readable card with Sphaira and no `/config/sys-clk`, append `--no-clock-log` to the probe command. The run keeps its timing and readbacks but reports `stock clocks unverified` and returns a failing validation status. Check `matrix-results.csv` before continuing. Only an otherwise clean unverified null control can seed an unverified sample. The option cannot run a matrix. Omit it on a logging card. A failed SD read still requires stopping and recovering before relaunch. An absent Atmosphère crash directory is accepted only after checking its parent.

The [24 December worker profile and A/B procedure](hardware/handheld-2026-12-24.md) records the matched null control and sampled run, the private trial checksum and the pending hardware launch. M10 remains open.
