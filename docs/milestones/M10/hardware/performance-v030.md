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
