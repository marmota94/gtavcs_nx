"""M10 hardware session: switch_m09_session.py's game run, plus the busy-route numbers M10-04 asks for.

    python tools/switch_m10_session.py preflight <evidence-dir>
    python tools/switch_m10_session.py game <evidence-dir> <run.cfg> [--label NAME] [--prompt TEXT] [--keep-card]
                                                                     [--settings vcs.ini]
    python tools/switch_m10_session.py route <evidence-dir> <label> [--from 90] [--to 390]
    python tools/switch_m10_session.py cadence <evidence-dir> <label> --from SEC --to SEC
    python tools/switch_m10_session.py profile <evidence-dir> <label> [--elf build/m04/private/gtavcs.elf] [--top 40]
    python tools/switch_m10_session.py check <evidence-dir> [--tag NAME]

`check` runs three launches one after the other, unattended (M10-03 / M10-09 / M10-10): tests/switch/m10-check.cfg (the
busy route with the stall log, then refused texture creations, then the orderly exit), m10-fault-save.cfg (a save cut
like a power cut) and m10-fault-save-after.cfg (the next start on that card), and writes check-<tag>.txt: the route's
numbers (90-290 s) and its stalls by kind, the faults, how each launch ended, the save cut and the card after it.
The command succeeds only when it has the full route window, all 15 texture refusals with zero GL errors,
the expected save-cut exit, and a clean recovery launch with a complete-size slot 1 file.

`game` is switch_m09_session.py's (screenshots privately under build/evidence/M10/screenshots/<label>). `route` reads
the run's perf.csv / gpu.csv / log into <label>-route.txt for the window FROM-TO (perf.csv t_s, the running sum of
game frame times):

- the mode the run started in (the log's `[video] output WxH` lines: 1280x720 handheld, 1920x1080 docked) and each
  change;
- game frames: count, frames/s (count / window), median / p95 / p99 / max frame time, the 30 fps frame budget,
  frames over 40 / 100 / 250 ms and the longest consecutive interval over 40 ms;
- whole-run completed GPU queries and their GL_TIME_ELAPSED median / p95;
- whole-run heap, streaming and cache counters, GL errors and new crash reports.

`cadence` checks guest progress and reports measured game flips, guest-clock rate and SDL stereo frames
pulled over a window in nxrun-results.txt. The window uses rig time. A zero-progress interval fails.

`profile` reads a run's sampler output (<label>/samples.txt: VCS_NX_SAMPLE_THREAD in the run file, src/switch/sampler.c)
and resolves each sampled pc and lr against the run's ELF symbols (the toolchain's nm in the container; the anchor
symbol gtavcs_sampler_start gives the load offset) into <label>-profile.txt: the share of samples per function (self),
per caller of the hottest functions, and per generated-code / runtime / library group.

NX_HOST names the console (default 192.168.1.91).
"""
import argparse
import csv
import os
from pathlib import Path
import re
import statistics
import sys

os.environ.setdefault("NX_HOST", "192.168.1.91")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import switch_m04_session as m04  # noqa: E402
import switch_m06_session as m06  # noqa: E402
import switch_m09_session as m09  # noqa: E402

m06.SHOTS = ROOT / "build/evidence/M10/screenshots"

# NX_NRO: send this NRO instead of build/m04/private/gtavcs.nro (for example the card's own copy of a candidate whose
# game code is unchanged); its SHA-256 is in the run's log as usual.
_game = m04.game


def _game_with_nro(*args, **kwargs):
    if os.environ.get("NX_NRO"):
        m04.NRO_LOCAL = Path(os.environ["NX_NRO"]).resolve()
    return _game(*args, **kwargs)


m04.game = _game_with_nro


def pct(values, q):
    return m06.percentile(values, q) if values else float("nan")


def rows(path):
    if not path.exists():
        return []
    with path.open(newline="") as f:
        return list(csv.DictReader(f))


def route(session, label, start, end):
    if not 0 <= start < end < float("inf"):
        raise ValueError("route window must be finite, nonnegative and increasing")
    run = session.evidence / label
    log_path = session.evidence / f"{label}-gtavcs.txt"
    if not log_path.exists():
        log_path = session.evidence / f"{label}-gtavcs.log"
    log = log_path.read_text(errors="replace") if log_path.exists() else ""
    out = [f"run {label}, window {start:g}-{end:g} s (perf.csv t_s)"]
    modes = re.findall(r"\[video\] output (\d+x\d+) on the (\d+x\d+) surface", log)
    out.append("modes: " + (" -> ".join(m for m, _ in modes) if modes else "no [video] output line"))
    samples = [r for r in rows(run / "perf.csv") if r.get("t_s") and r.get("frame_ms")]
    perf = [r for r in samples if start <= float(r["t_s"]) <= end]
    frames = [float(r["frame_ms"]) for r in perf]
    ok = bool(frames and float(samples[0]["t_s"]) <= start and float(samples[-1]["t_s"]) >= end)
    if not ok:
        out.append("incomplete measurement window")
    if frames:
        span = end - start
        budget_30 = 1000.0 / 30.0
        over_30 = 0
        slow_30, longest_30 = 0.0, 0.0
        slow, longest = 0.0, 0.0
        for ms in frames:
            if ms > budget_30:
                over_30 += 1
                slow_30 += ms
                longest_30 = max(longest_30, slow_30)
            else:
                slow_30 = 0.0
            slow = slow + ms if ms > 40 else 0.0
            longest = max(longest, slow)
        fps = len(frames) / span
        p95 = pct(frames, 0.95)
        out.append(f"game frames: n={len(frames)} fps={fps:.1f} median={statistics.median(frames):.1f} ms "
                   f"p95={p95:.1f} ms p99={pct(frames, 0.99):.1f} ms max={max(frames):.1f} ms")
        out.append(f"  30 fps budget ({budget_30:.2f} ms): {over_30}/{len(frames)} frames over budget, "
                   f"longest consecutive interval {longest_30:.0f} ms")
        out.append(f"  over 40 ms: {sum(f > 40 for f in frames)}, over 100 ms: {sum(f > 100 for f in frames)}, "
                   f"over 250 ms: {sum(f > 250 for f in frames)}; longest slow interval {longest:.0f} ms")
        for key in ("game_ms", "render_ms", "wait_ms", "iop_ms", "host_ms", "host_max_ms", "gl_ms", "host_fps",
                    "tex_create_us", "tex_decode_us", "tex_uploads", "tex_kb", "audio_ms"):
            if key in perf[0]:
                vals = [float(r[key]) for r in perf if r.get(key)]
                if vals:
                    out.append(f"  {key}: median={statistics.median(vals):.1f} p95={pct(vals, 0.95):.1f} "
                               f"max={max(vals):.1f}")
        if "underruns" in perf[0]:
            under = [int(float(r["underruns"])) for r in perf if r.get("underruns")]
            out.append(f"  audio underruns in the window: {sum(under)}")
    else:
        out.append("game frames: none in the window (no perf.csv?)")
        ok = False
    gpu = sorted(rows(run / "gpu.csv"), key=lambda r: int(r["frame"]))
    vals = [float(r["gpu_ms"]) for r in gpu if r.get("gpu_ms")]
    if vals:
        # gpu.csv lacks timestamps and queries may be dropped or finish out of order.
        late = vals[len(vals) // 4:]
        out.append(f"gpu.csv (whole run, {len(vals)} timed presents): GL_TIME_ELAPSED median={statistics.median(vals):.2f} "
                   f"p95={pct(vals, 0.95):.2f} ms; last three quarters median={statistics.median(late):.2f} "
                   f"p95={pct(late, 0.95):.2f} ms")
    heaps = re.findall(r"heap_in_use=(\d+) heap_obtained=(\d+)", log)
    if heaps:
        out.append(f"heap in use / obtained: first {int(heaps[0][0]) / 2**20:.1f} / {int(heaps[0][1]) / 2**20:.1f} MiB, "
                   f"last {int(heaps[-1][0]) / 2**20:.1f} / {int(heaps[-1][1]) / 2**20:.1f} MiB, "
                   f"max in use {max(int(h[0]) for h in heaps) / 2**20:.1f} MiB ({len(heaps)} lines)")
    errors = re.findall(r"gl errors ([1-9]\d*)", log)
    out.append(f"GL error lines with errors: {len(errors)}")
    before = session.evidence / f"crash-before-{label}.txt"
    after = session.evidence / f"crash-after-{label}.txt"
    if before.is_file() and after.is_file():
        crashes = set(after.read_text().splitlines()) - set(before.read_text().splitlines())
        out.append(f"new crash reports: {len(crashes)}")
    else:
        out.append("new crash reports: unknown (before/after listings missing)")
    reads = re.findall(r"\[stream\] (\d+) reads, ([\d.]+) MB, ([\d.]+) ms reading", log)
    if reads:
        out.append(f"streaming ({len(reads)} reported intervals, whole run): {sum(int(n) for n, _, _ in reads)} reads, "
                   f"{sum(float(mb) for _, mb, _ in reads):.1f} MiB, "
                   f"{sum(float(ms) for _, _, ms in reads):.1f} ms reader time")
    queues = re.findall(r"post waits \d+ \(([\d.]+) ms/s\).*?fence wait ([\d.]+) ms/s; "
                        r"GS stage drains \d+ \(\d+ waited, ([\d.]+) ms/s\)", log)
    if queues:
        for name, reports in zip(("post", "fence", "GS drain"), zip(*queues)):
            rates = list(map(float, reports))
            out.append(f"worker {name} waits ({len(rates)} whole-run intervals): "
                       f"median {statistics.median(rates):.1f}, peak {max(rates):.1f} ms/s")
    cache = re.findall(r"^\[rsl-world\] memory: (.*)$", log, re.M)
    if cache:
        out.append(f"RSL cache (last of {len(cache)} reports): {cache[-1]}")
    backlog = re.findall(r"\[gs-hw\] textures waiting for the creation budget: (\d+) \((\d+) deferred, "
                         r"(\d+) draws left out so far\)", log)
    if backlog:
        out.append(f"texture backlog (whole run): max sampled queue {max(int(q) for q, _, _ in backlog)}, "
                   f"last counters {backlog[-1][1]} deferred / {backlog[-1][2]} draws skipped")
    text = "\n".join(out) + "\n"
    (session.evidence / f"{label}-route.txt").write_text(text)
    for line in out:
        session.say(line)
    return ok


def cadence(session, label, start, end):
    if not 0 <= start < end < float("inf"):
        raise ValueError("cadence window must be finite, nonnegative and increasing")
    path = session.evidence / f"{label}-results.txt"
    log = path.read_text(errors="replace") if path.is_file() else ""
    progress = [(float(t), int(frames), int(audio)) for t, frames, audio in re.findall(
        r"^progress t=([\d.]+) host_frames=\d+ game_frames=(\d+).*? audio_frames=(\d+)\b", log, re.M
    ) if start <= float(t) <= end]
    clock = [(float(t), float(guest)) for t, guest in re.findall(
        r'^command t=([\d.]+) at=\S+ command="gameinfo" status=ok reply=".*?\| game time ([\d.]+) s\b', log, re.M
    ) if start <= float(t) <= end]
    out = [f"run {label}, window {start:g}-{end:g} s (rig time)"]
    ok = False
    if len(progress) < 2 or len(clock) < 2:
        out.append("need two progress reports and two gameinfo checkpoints in the selected window")
    else:
        first, last = progress[0], progress[-1]
        first_clock, last_clock = clock[0], clock[-1]
        if all(a[0] < b[0] for points in (progress, clock) for a, b in zip(points, points[1:])):
            durations = [b[0] - a[0] for a, b in zip(progress, progress[1:])]
            rates = [(b[1] - a[1]) / dt for a, b, dt in zip(progress, progress[1:], durations)]
            audio = [(b[2] - a[2]) / dt for a, b, dt in zip(progress, progress[1:], durations)]
            guest = last_clock[1] - first_clock[1]
            wall = last_clock[0] - first_clock[0]
            elapsed = last[0] - first[0]
            out.append(f"{first[0]:.3f}-{last[0]:.3f} s: {(last[1] - first[1]) / elapsed:.2f} game flips/s, "
                       f"{min(rates):.2f}-{max(rates):.2f} per reporting interval")
            out.append(f"{first_clock[0]:.3f}-{last_clock[0]:.3f} s: {guest:.1f} guest seconds in {wall:.3f} wall seconds")
            out.append(f"SDL stereo frames pulled per second: {(last[2] - first[2]) / elapsed:.0f}, "
                       f"{min(audio):.0f}-{max(audio):.0f} per reporting interval")
            ok = min(rates) > 0 and min(audio) > 0 and all(a[1] < b[1] for a, b in zip(clock, clock[1:]))
            if not ok:
                out.append("stopped or reversed game, guest-clock or audio progress within the selected window")
        else:
            out.append("report timestamps must increase")
    report = "\n".join(out) + "\n"
    (session.evidence / f"{label}-cadence.txt").write_text(report)
    for line in out:
        session.say(line)
    return ok


def elf_symbols(elf):
    """(address, size, name) of the ELF's functions, sorted, via the toolchain container's nm."""
    import subprocess
    elf = Path(elf).resolve()
    out = subprocess.run(["docker", "run", "--rm", "--network=none", "--mount",
                          f"type=bind,source={elf.parent},target=/e,readonly", m04.IMAGE,
                          "/opt/devkitpro/devkitA64/bin/aarch64-none-elf-nm", "-n", "-S", "-C", "--defined-only",
                          f"/e/{elf.name}"], capture_output=True, text=True, check=True).stdout
    syms = []
    for line in out.splitlines():
        parts = line.split(" ", 3)
        if len(parts) == 4 and parts[2] in "tTwW":
            syms.append((int(parts[0], 16), int(parts[1], 16), parts[3]))
        elif len(parts) == 3 and parts[1] in "tTwW":
            syms.append((int(parts[0], 16), 0, parts[2]))
    syms.sort()
    return syms


def profile(session, label, elf, top):
    import bisect
    from collections import Counter
    path = session.evidence / label / "samples.txt"
    lines = path.read_text().splitlines()
    head = lines[0]
    anchor = int(re.search(r"anchor ([0-9a-f]+)", head).group(1), 16)
    syms = elf_symbols(elf)
    starts = [a for a, _, _ in syms]
    anchor_sym = next(a for a, _, n in syms if n == "gtavcs_sampler_start")
    delta = anchor - anchor_sym

    def name(addr):
        a = addr - delta
        i = bisect.bisect_right(starts, a) - 1
        if i < 0:
            return f"?{addr:x}"
        s, size, n = syms[i]
        return n if not size or a < s + size else f"{n}+{a - s:#x}?"

    self_count, callers, total = {}, {}, Counter()
    for line in lines[1:]:
        parts = line.split()
        c, pc, lr = int(parts[0]), parts[1], parts[2]
        thread = parts[3] if len(parts) > 3 else "t?"
        thread = "main" if thread == "main0" else thread
        total[thread] += c
        f = name(int(pc, 16))
        self_count.setdefault(thread, Counter())[f] += c
        callers.setdefault(thread, {}).setdefault(f, Counter())[name(int(lr, 16))] += c

    def group(n):
        if n in ("svcWaitProcessWideKeyAtomic", "svcWaitSynchronization", "svcSleepThread"):
            return "wait / sleep"
        if n in ("svcArbitrateLock", "svcArbitrateUnlock", "mutexLock", "mutexUnlock"):
            return "mutex / arbitration"
        if re.fullmatch(r"_?(?:malloc|free|calloc|realloc|memalign)(?:_r)?", n) or n.startswith(("operator new", "operator delete")):
            return "allocator"
        if n.startswith(("FUN_", "fn_")):
            return "generated game code"
        if n.startswith(("ps2", "PS2", "GS", "VU", "vu1", "Vu", "gs_", "vcs", "ps2_")) or "::" in n:
            return "runtime / port (C++)"
        if n.startswith(("mem", "str", "__", "_")):
            return "libc / compiler"
        return "other (Mesa, SDL, libs)"

    out = [head, f"load offset {delta:#x}"]
    for thread in sorted(total):
        n = total[thread]
        groups = Counter()
        for f, c in self_count[thread].items():
            groups[group(f)] += c
        out += ["", f"== thread {thread}: {n} samples", "by group:"]
        out += [f"  {c * 100 / n:5.1f}%  {g}" for g, c in groups.most_common()]
        out += ["", f"top {top} functions (self):"]
        for f, c in self_count[thread].most_common(top):
            out.append(f"  {c * 100 / n:5.1f}%  {f}")
        out += ["", "callers (lr) of the top 12:"]
        for f, _ in self_count[thread].most_common(12):
            out.append(f"  {f}:")
            for g, c in callers[thread][f].most_common(5):
                out.append(f"      {c * 100 / n:5.1f}%  <- {g}")
    (session.evidence / f"{label}-profile.txt").write_text("\n".join(out) + "\n")
    print("\n".join(out))
    return True


def wait_ftp(session, seconds=180):
    import socket
    import time
    end = time.time() + seconds
    while time.time() < end:
        try:
            socket.create_connection((m04.HOST, m04.PORT), timeout=3).close()
            return True
        except OSError:
            time.sleep(5)
    session.say("FTP did not come back")
    return False


def spikes(log):
    from collections import Counter
    total, n = Counter(), 0
    for line in log.splitlines():
        m = re.match(r"\[rhi-spike\] present \d+: (\d+) ms, (\d+) in GL calls:(.*)", line)
        if not m:
            continue
        n += 1
        ms, gl = int(m.group(1)), int(m.group(2))
        for k, v in re.findall(r" (\w+) (\d+) ms x\d+", m.group(3)):
            total[k] += int(v)
        total["outside GL"] += ms - gl
        total["all"] += ms
    out = [f"main-thread frames over 100 ms: {n}, {total['all'] / 1000:.1f} s in all"]
    out += [f"  {k:12} {v / 1000:6.1f} s" for k, v in total.most_common() if k != "all"]
    return out


def check(session, tag):
    runs = [("tests/switch/m10-check.cfg", f"check-route-{tag}", False, None),
            ("tests/switch/m10-fault-save.cfg", f"check-savecut-{tag}", False, "[fault] save cut"),
            ("tests/switch/m10-fault-save-after.cfg", f"check-saveafter-{tag}", True, None)]
    out = []
    passed = 0
    for config, label, keep, expected in runs:
        if not wait_ftp(session):
            out.append(f"{label}: the console did not come back; stopped")
            break
        ok = m06.game(session, config, label, None, keep, expect_failure=expected)
        log_path = session.evidence / f"{label}-gtavcs.log"
        if not log_path.exists():
            log_path = session.evidence / f"{label}-gtavcs.txt"
        log = log_path.read_text(errors="replace") if log_path.exists() else ""
        details = []
        exit_lines = [l for l in log.splitlines() if re.search(r"\[core\] orderly stop|closing the audio|audio closed|did not "
                                                                   r"close|SDL_Quit skipped|\[shutdown\]|\[fault\] save cut", l)]
        details += ["  " + l[:160] for l in exit_lines]
        if config.endswith("/m10-check.cfg"):
            window_complete = route(session, label, 90, 290)
            details += ["  " + l for l in (session.evidence / f"{label}-route.txt").read_text().splitlines()[2:]
                        if l.startswith(("incomplete", "game frames:", "  over 40 ms:", "  audio underruns"))]
            details += ["  " + l for l in spikes(log)]
            faults = [l for l in log.splitlines() if l.startswith("[fault] texture")]
            errors = re.findall(r"gl errors [1-9]", log)
            details.append(f"  texture creations refused: {len(faults)}; GL error lines: {len(errors)}")
            ok = ok and window_complete and len(faults) == 15 and not errors
        else:
            details += ["  " + l[:160] for l in log.splitlines() if l.startswith("[MC]") or "VCS_TEST_SAVE" in l
                        or l.startswith("[test-save]") or "save" in l.lower() and l.startswith("[vcs")][:20]
            if keep:
                card = session.evidence / f"userdata-after-{label}.txt"
                tree = card.read_text() if card.is_file() else ""
                slot = re.search(r"^.*?/tests/m10-fault-save/mc0/BASLUS-21590GTA40001/1 [^\t\n]+\t98304$", tree, re.M)
                details.append(f"  recovered slot 1 file has the expected size: {bool(slot)}")
                ok = ok and bool(slot)
        out.append(f"== {label}: {'PASS' if ok else 'FAIL'}")
        out.extend(details)
        if not ok:
            break
        passed += 1
    text = "\n".join(out) + "\n"
    (session.evidence / f"check-{tag}.txt").write_text(text)
    print(text)
    return passed == len(runs)


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "check":
        ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
        ap.add_argument("command")
        ap.add_argument("evidence")
        ap.add_argument("--tag", default="1")
        a = ap.parse_args()
        session = m04.Session(a.evidence)
        return 0 if check(session, a.tag) else 1
    if len(sys.argv) > 1 and sys.argv[1] == "profile":
        ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
        ap.add_argument("command")
        ap.add_argument("evidence")
        ap.add_argument("label")
        ap.add_argument("--elf", default=str(ROOT / "build/m04/private/gtavcs.elf"))
        ap.add_argument("--top", type=int, default=40)
        a = ap.parse_args()
        session = m04.Session(a.evidence)
        return 0 if profile(session, a.label, a.elf, a.top) else 1
    if len(sys.argv) > 1 and sys.argv[1] in ("route", "cadence"):
        ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
        ap.add_argument("command")
        ap.add_argument("evidence")
        ap.add_argument("label")
        ap.add_argument("--from", dest="start", type=float, default=90, required=sys.argv[1] == "cadence")
        ap.add_argument("--to", dest="end", type=float, default=390, required=sys.argv[1] == "cadence")
        a = ap.parse_args()
        session = m04.Session(a.evidence)
        report = cadence if a.command == "cadence" else route
        ok = report(session, a.label, a.start, a.end)
        check_name = "cadence progress" if a.command == "cadence" else "route"
        session.say(f"RESULT {check_name} {'PASS' if ok else 'FAIL'}")
        return 0 if ok else 1
    return m09.main()


if __name__ == "__main__":
    raise SystemExit(main())
