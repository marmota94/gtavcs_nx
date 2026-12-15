# M10 performance on upstream v0.3.0

## Handheld precheck, 2026-12-14

The run intended to be `route-docked-5-cold` reported handheld operation and 1280×720 output throughout.
It is archived privately as `route-handheld-precheck`. It started with a clean test profile. The console
was already running when the session began. Boot reported HOS `00160500` and libnx `4.12.0-1`, with
application mode (`applet=0`). Program ID `05446530ACA7E000` had official-charger handheld sys-clk
entries of 1785/768/1600 MHz. The in-run clocks and charger state remain unverified.

Root commit `fefc7f79d167e1dfac9c01ad21909d8702a9f170`, NRO SHA-256
`cb20fca5b629e55c1d49309e0467334d68f1fc18c1cecfe506abb90c7b8c14a6`.
The 16:9 / 1x internal route completed 420 s and exited cleanly, with zero new crash reports, GL error
lines or audio underruns in the sample window. The cruise crossed its loop point and the world and HUD
were visible at the three screenshot checkpoints. Those stills establish visible gameplay at the
checkpoints. The third shows the rig camera close to the vehicle beside a building.

| 90–390 s | Result |
|---|---|
| Game frames | 5,021 (16.7 fps), 31.9 ms median, 170.5 ms p95, 288.7 ms p99 |
| Sustained slow interval | 1,584 ms longest consecutive interval of frames over 40 ms |
| Stage medians | 23.1 ms game, 22.7 ms host, 11.2 ms GL |
| Texture creation | 36.4 ms p95 and 175.1 ms max per game-frame sample |
| Peak heap in use | 961.3 MiB |

The native disc stream reported 1,421 reads, 153.1 MiB and 5,177.9 ms of reader time in 63 logged
intervals across the full run. The last of 41 RSL reports showed 273.2 MiB of recordings against the
256 MiB eviction threshold, 2,139 drops in one sweep, and 193 recordings made again. This covers seven
minutes and leaves sustained heap and cache behavior for the soak. The GS creation queue reached 60 in
its sampled reports, with 13,147 deferrals and 433,738 skipped draws at the last sample. Visual recovery
and the cost of skipped draws during streaming need the controlled texture comparison.

## 25 fps cadence precheck, 2026-12-14

Root commit `dc07d9d756a3c10c65d42226351728fe4902658d`, NRO SHA-256
`9da537bfb6eb1a0245cb26ea47fdc41b8dec03bcb6a9c35a8e7d42c07d17124d`.
The Switch verified the deployed NRO hash after the 85 s launch and logged the 25.00 fps cap
with independent timing. `VCS_TIMESTEP` was unset. At 1x, 16:9 and 1280×720 handheld output,
standing outdoors at Fort Baxter, 499 game frames in the 55–75 s CSV window gave 24.9 fps,
40.1 ms median and 57.6 ms p95. There were zero audio underruns in that window.
Between the 50.017 s and 80.017 s `gameinfo` readings, the guest clock advanced from 30.9 s
to 60.8 s (29.9 s over 30.0 s of host time). The run exited cleanly with no new crash reports.
SDL pulled 1,442,816 stereo frames in 30.039 s (48.03 kHz).
Moving gameplay, the timed mission, audible cadence and corresponding 30/variable comparisons
remain open.

## Native internal resolution probes, 2026-12-14

Both runs used the same NRO as the 25 fps precheck. They used `PS2X_HW_SCALE=0`, 16:9 and separate
`PS2X_HW_FRAME` settings. Both physically output 1280×720 in handheld mode. The GS scales the active
640×448 picture to the requested dimensions and allocates targets at least 512 guest lines high.
The pass timings confirm rendering into the corresponding padded GS targets. The clocks were
unverified during these runs.

| Internal picture | Observed GS target | Game fps | Game median / p95 | GPU p95, whole launch | Peak heap in use |
|---|---|---|---|---|---|
| 1280×720 | 1280×823 | 15.0 | 50.3 / 129.0 ms | 43.22 ms | 624.1 MiB |
| 1920×1080 | 1920×1234 | 10.1 | 74.5 / 303.7 ms | 60.35 ms | 627.5 MiB |

The game metrics cover 57–88 s in `perf.csv`. At 75 s the 720p capture showed the opening interior
cutscene and the 1080p capture showed a partial outdoor view with no HUD. The 90 s `gameinfo` replies
still reported scripted cameras and interior area 2. This limits the figures to these launch scenes.
Both launches exited cleanly after 105 s, with zero new crashes, GL error lines and audio underruns
in the sample windows. The busy outdoor route at both internal sizes remains open.

## Stock-clock handheld city route, 2026-12-14 to 2026-12-15

The cold-profile launch used the same NRO as the 25 fps precheck, with 16:9, 1x internal scale,
1280×720 handheld output and `PS2X_GL_SPIKE_MS=100`. The console remained on the official charger.
The title-specific sys-clk entries were temporarily suspended. After the stock-clock reset,
all 48 ten-second sys-clk samples per launch reported 1020 MHz CPU, 307.2 MHz GPU and 1600 MHz
EMC. The sampling intervals include the launches and readback. The warm launch preserved the
cold launch's test profile and used the same config and NRO.

| 90–390 s | Cold profile | Warm relaunch |
|---|---|---|
| Game frames | 2,723 (9.1 fps) | 2,799 (9.3 fps) |
| Median / p95 / p99 | 68.4 / 385.4 / 483.3 ms | 65.5 / 375.4 / 489.6 ms |
| Longest consecutive interval with frames over 40 ms | 16.35 s | 20.83 s |
| Game / host / GL medians | 32.0 / 38.9 / 17.2 ms | 32.4 / 41.6 / 18.3 ms |
| Texture creation per game-frame sample, p95 / max | 58.5 / 174.2 ms | 57.2 / 177.0 ms |
| Audio underruns in the window | 1 | 0 |
| Peak heap in use | 896.1 MiB | 918.7 MiB |

Both launches reached outdoor driving by the 90 s report and stayed outdoors at subsequent
`gameinfo` checkpoints. Both exited after 420 s with zero GL error lines or new crash reports.
The cold run's three captures show the world and HUD. Over the entire cold/warm launches the
readers recorded 1,120/1,134 reads, 113.7/117.1 MiB and 4.44/4.64 s of reader time. The last RSL
reports showed 250.6/256.1 MiB of recordings and 0/146 evictions. The GS creation queue reached
151/321 in its sampled reports. The last samples counted 8,836/9,827 deferrals and
322,486/387,087 skipped draws.

Across the full launches, including startup, 123/108 main-thread frames over 100 ms took
18.8/17.1 s. GL texture creation accounted for 0.7/0.8 s and deletion for 1.3/1.7 s.
Passes accounted for 5.7/4.6 s and time outside GL for 8.0/6.9 s.

## Texture creation budget comparison, 2026-12-15

The first budget-off launch reached a different scene during the sample window. Its 120 s capture
showed the opening cutscene while the budgeted launches were driving outdoors. It is excluded from
the route comparison.

The measured pair used the same NRO and separately seeded copies of the same post–first mission
card. Each launch primed the outdoor scene, entered the car and started the city cruise at 58 s.
Both used handheld 1280×720 output, 16:9 and 1x internal scale. The GS creation budget was 12 ms for
`texture-soldier-on` and 0 for `texture-soldier-off`. The GL deletion budget was active throughout.
All clock samples during the 90–160 s window reported 1020 / 307.2 / 1600 MHz. The enabled launch had
one 1785 / 76.8 / 1600 MHz sample outside that window.

| 90–160 s | Budget on | Budget off |
|---|---:|---:|
| Game frames/s | 10.7 | 9.4 |
| Game-frame median / p95 | 66.3 / 308.8 ms | 66.6 / 381.1 ms |
| Longest consecutive interval above 40 ms | 6.18 s | 8.91 s |
| Main-thread frames over 100 ms | 13 | 40 |
| Texture creation time in those slow host frames, total / max | 90 / 14 ms | 4,160 / 1,099 ms |

The game metrics use `perf.csv`. The host stall counts use the enclosing 10 s progress intervals
in the game log. Both launches were outdoors at every measured `gameinfo` checkpoint and exited
after 180 s with zero new crash reports, GL error lines and measured audio underruns. The two stills
showed the world and HUD at different points on the route. The enabled capture logged a sampled
queue of up to 55 textures and 150,046 skipped draws by its last report. Visual recovery between
captures and the deletion budget's independent effect remain open.

The first timed-mission probe started from the early-story test card. After the rig requested
mission 59, guest frames and game time stopped advancing at the 40 s checkpoint while the host
loop kept running. The launch still exited at 150 s. The later cap changes and audio callback
activity from that launch do not establish timed gameplay or mission cadence.

## Seeded timed-mission retry, 2026-12-15

The original sys-clk configuration was restored byte for byte before this retry. It used an isolated
copy of the post–first mission card, the `9da537bf` NRO, 4:3 at 1x internal and 1280×720 handheld
output. The mission `Hose the Hoes` ran its girls' countdown. The sequence used the ordinary limiter
at caps of 25, 30 and 60. There was no forced guest time step.

| Configured cap | Actual game flips/s | Guest seconds / wall seconds | Applied countdown units per guest second |
|---|---:|---:|---:|
| 25 | 21.97 | 29.6 / 29.994 | 1.209 |
| 30 | 18.54 | 18.9 / 19.999 | 1.232 |
| 60, varying under load | 18.25 | 22.9 / 24.988 | 1.240 |

Game flips and elapsed clocks use rig samples inside each cap phase. The countdown rates come from
the mission's `[script-timing]` rows and are close to the upstream PS2 reference of 1.2 units per
guest second. The 25 and 30 caps fell short of their requested actual rates during this mission.
Long-pressing Capture saved four private Switch A/V clips of roughly 27–30 s, including the mission
intro and countdown. Each clip had non-silent 48 kHz stereo audio, with audio and video stream
durations within 19 ms of each other. This measures the captured stream durations. Speech/effects
synchronization at verified 25 and 30 gameplay fps remains open.

The subsequent seeded 720p outdoor attempt returned to Sphaira, but FTP could no longer read
the game log, boot log or result file. Sphaira showed the microSD at 0.0 GB. FTP acknowledged
`NOOP` while read-only listings of `/switch`, the game folder and `/config/sys-clk` failed with
I/O errors. The 1080p outdoor attempt and fault batch paused while storage was unavailable.

## Seeded native-resolution outdoor runs, 2026-12-15

When the microSD became readable again, FTP recovered the original 720p launch's log, both CSVs
and screenshots. The 1080p launch then completed from a separate copy of the same seed card.
Both used `PS2X_HW_SCALE=0`, a distinct `PS2X_HW_FRAME`, and 1280×720 handheld output. The GS
pass sizes below include bottom padding. Both runs showed the world and HUD and were outdoors with
the rear vehicle camera at the measured checkpoints. Both ended after 180 s and recorded a clean
exit, zero new crash reports, zero GL error lines and zero audio underruns in the measurement
window. The original sys-clk config was back in place. Exact clocks were unmeasured.

| Internal picture | GS target | Game frames / fps | Median / p95 / p99 | Longest interval above 40 ms | GPU p95, whole launch | Peak heap in use |
|---|---|---|---|---|---|---|
| 1280×720 | 1280×823 | 1,046 / 14.9 | 50.0 / 163.9 / 275.6 ms | 1.83 s | 46.17 ms | 861.9 MiB |
| 1920×1080 | 1920×1234 | 501 / 7.2 | 96.5 / 511.9 / 599.0 ms | 1.72 s | 79.38 ms | 813.3 MiB |

Game metrics use 90–160 s of `perf.csv`. At the 120 s rig checkpoint the 720p run had travelled
1,859.5 m and the 1080p run 865.6 m. This shows the pace limit during real outdoor play. Different
route distances in the sample prevent a matched-scene GPU or heap comparison.
