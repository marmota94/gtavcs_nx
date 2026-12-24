"""Stage, run and compare the M10 handheld renderer matrix.

Prepare needs the two local builds and a host Vulkan conformance reference.
Run needs Sphaira and a test profile with a post-Soldier memory card. The live
card is never read or changed. Compare can run offline against saved captures.
"""
import argparse
import csv
import ftplib
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import statistics
import subprocess
import sys
import zlib
from datetime import datetime, timezone

import switch_m05_session as m05
import switch_m10_session as m10

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "tests/switch/m10-seeded-route.cfg"
ROUTE = ROOT / "upstream/tools/routes/city.txt"
MEST = ROOT / "build/evidence/M10"
START, END = 90, 160
BUDGET = 1000.0 / 30
# Separate verbose stall attribution from the one-setting pacing comparison.
NULL_DIAGNOSTICS = {
    "null-stalls": {"PS2X_WAIT_LOG": "12", "PS2X_WAIT_LOG_MAX": "1024", "VCS_TIMING_LOG": "1",
                    "VCS_NATIVE_INFLATE_LOG": "1", "VCS_RSL_SLOW_LOG": "1"},
    "null-deadline": {"PS2X_HOST_PACED": "0"},
}
PROBES = ("null-control", "null-sample", *NULL_DIAGNOSTICS, "bc", "c", "b", "0", "gl", "540p")
# Keep the one-off 540p run outside the checksummed 32-launch plan.
PROBE_540P = {"PS2X_HW_SCALE": "0", "PS2X_HW_FRAME": "960x540", "PS2X_HW_RT_LOG": "1"}
VARIANTS = {
    "wide": {},
    "narrow": {"PS2X_HW_WIDE_SCALE": "0"},
    "360p": {"PS2X_HW_SCALE": "0", "PS2X_HW_FRAME": "640x360"},
    "360p-cap30": {"PS2X_HW_SCALE": "0", "PS2X_HW_FRAME": "640x360", "VCS_FPS": "30"},
    "360p-recorded": {"PS2X_HW_SCALE": "0", "PS2X_HW_FRAME": "640x360", "PS2X_HW_POSTFX": "0"},
    "360p-fulltex": {"PS2X_HW_SCALE": "0", "PS2X_HW_FRAME": "640x360", "PS2X_HW_TEX_BUDGET_MS": "0"},
    "270p": {"PS2X_HW_SCALE": "0", "PS2X_HW_FRAME": "480x270"},
}
LOG_BACKEND = re.compile(r"^\[present\] (OpenGL|deko3d|null) on ", re.M)
CAMERA = re.compile(r'^command t=[\d.]+ at=(\d+(?:\.\d+)?) command="gameinfo" status=ok reply="(.*)"$', re.M)
CRUISE = re.compile(r'^command t=[\d.]+ at=(\d+(?:\.\d+)?) command="cruise status" status=ok reply="ok 1 (\d+) ([\d.]+) ([\d.]+) (\d+)"$', re.M)
SAFE_PROFILE = re.compile(r"[a-zA-Z0-9_-]{1,48}")
CARD_COMPONENT = re.compile(r"[a-zA-Z0-9_. -]{1,128}")


def digest(path):
    with Path(path).open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def config(profile, backend, variant, probe=None, dump_frame=None):
    settings = PROBE_540P if variant == "540p" else VARIANTS[variant]
    overrides = {"VCS_RHI": backend, **settings}
    if backend != "null":
        overrides["VCS_NX_PRESENT_STATS"] = "1"
    if probe and backend == "null":
        overrides.update(PS2X_RENDER_THREAD_LOG="1", PS2X_WAIT_LOG="33")
        overrides.update(NULL_DIAGNOSTICS.get(probe, {}))
        if probe == "null-sample":
            overrides.update(VCS_NX_SAMPLE_THREAD="4,6", VCS_NX_SAMPLE_HZ="500",
                             VCS_NX_SAMPLE_FROM="95", VCS_NX_SAMPLE_TO="155",
                             VCS_NX_SAMPLE_OUT=f"userdata/tests/{profile}/samples.txt")
    elif probe:
        overrides["PS2X_HW_POSTFX"] = "bc" if probe in ("gl", "540p") else probe
        if dump_frame:
            overrides.update(PS2X_HW_DUMP=str(dump_frame), PS2X_HW_DUMP_STEPS="1")
    base = BASE.read_text().replace("m10-seeded-route", profile).replace(
        "userdata/m06-city.txt", f"userdata/tests/{profile}/city.txt")
    lines = [line for line in base.splitlines()
             if not line.startswith("env PS2X_GL_SPIKE_MS=")
             and not (backend == "null" and " screenshot " in line)
             and not (line.startswith("env ") and line.split(" ", 1)[1].split("=", 1)[0] in overrides)]
    if probe:
        lines.extend(["at 90 cruise status", "at 160 cruise status"])
        if backend != "null":
            # After timing, hold the same westbound straight for the effect comparison.
            lines.extend([f"at 163 cruise start userdata/tests/{profile}/city.txt 0 loop from 2200",
                          "at 175 cruise status", f"at 175 screenshot userdata/tests/{profile}/scene.png"])
    return "\n".join([lines[0], *[f"env {key}={value}" for key, value in overrides.items()], *lines[1:]]) + "\n"


def prepare(bundle, game, control, rhi, reference):
    if bundle.exists() and any(bundle.iterdir()):
        raise ValueError(f"bundle is not empty: {bundle}")
    files = {"matrix-game.nro": game, "control-gl.nro": control, "deko3d-rhi.nro": rhi}
    for source in files.values():
        if not source.is_file():
            raise ValueError(f"NRO is missing: {source}")
    if not (reference / "index.tsv").is_file():
        raise ValueError(f"Vulkan conformance reference is missing: {reference}")
    bundle.mkdir(parents=True, exist_ok=True)
    for name, source in files.items():
        shutil.copyfile(source, bundle / name)
        if (source.parent / "manifest.json").is_file():
            shutil.copyfile(source.parent / "manifest.json", bundle / f"{name}.json")
    shutil.copytree(reference, bundle / "vulkan-reference")
    shutil.copyfile(ROUTE, bundle / "city.txt")
    (bundle / "plan.json").write_text(json.dumps({
        "nro_sha256": {name: digest(bundle / name) for name in files},
        "route_sha256": digest(bundle / "city.txt"),
        "variants": VARIANTS, "window_seconds": [START, END],
        "control": "Original GL build, 16:9 at 1x; candidate GL and deko3d share the same game NRO.",
        "null_control": "Candidate at 360p, one run per round. The GPU draws only a blank display.",
    }, indent=2) + "\n")
    print(f"Prepared {bundle}")


def tasks_for(rounds):
    tasks = [("original-gl", "opengl", "wide", 0)]
    for repeat in range(1, rounds + 1):
        variants = list(enumerate(VARIANTS))
        if repeat % 2 == 0:
            variants.reverse()
        for i, variant in variants:
            pair = ("opengl", "deko3d") if (i + repeat) % 2 else ("deko3d", "opengl")
            if variant == "360p":
                pair = (*pair, "null") if repeat % 2 else ("null", *pair)
            tasks += [(f"{backend}-{variant}-r{repeat}", backend, variant, repeat) for backend in pair]
    tasks.append(("original-gl-end", "opengl", "wide", 0))
    return tasks


def get_seed(profile):
    if not SAFE_PROFILE.fullmatch(profile):
        raise ValueError("seed must name an existing isolated test profile")
    source = f"{m10.m04.GAME}/userdata/tests/{profile}/mc0"
    with m10.m04.connect() as ftp:
        tree = m10.m04.walk(ftp, source, depth=2)
        files = {}
        for remote, size in tree.items():
            if size == "d":
                continue
            relative = PurePosixPath(remote.removeprefix(source + "/"))
            if relative.is_absolute() or any(part in (".", "..") or not CARD_COMPONENT.fullmatch(part) for part in relative.parts):
                raise ValueError(f"unexpected test-card path: {relative}")
            if size > 1024 * 1024 or sum(map(len, files.values())) + size > 16 * 1024 * 1024:
                raise ValueError("test card exceeds the matrix's readback budget")
            content = io.BytesIO()
            ftp.retrbinary(f"RETR {remote}", content.write)
            if len(content.getvalue()) != size:
                raise ValueError(f"incomplete test-card file: {relative}")
            files[str(relative)] = content.getvalue()
    if not any(name.startswith("BASLUS-21590GTA4") and len(data) == 98304 for name, data in files.items()):
        raise ValueError(f"{profile} has no complete SLUS-21590 save. Use a post-Soldier test-card copy.")
    return files


def stage_seed(profile, files):
    root = f"{m10.m04.GAME}/userdata/tests"
    dest = f"{root}/{profile}"
    with m10.m04.connect() as ftp:
        # A new session ID gives each run its own settings, cache and copy of the test card.
        if m10.m04.listing(ftp, root) is None:
            ftp.mkd(root)
        ftp.mkd(dest)
        ftp.mkd(f"{dest}/mc0")
        created = {PurePosixPath(".")}
        for relative, data in sorted(files.items()):
            path = PurePosixPath(relative)
            for parent in reversed(path.parents):
                if parent not in created:
                    ftp.mkd(f"{dest}/mc0/{parent}")
                    created.add(parent)
            ftp.storbinary(f"STOR {dest}/mc0/{path}", io.BytesIO(data))


def run_conformance(session, bundle):
    # Reuse the public RHI session collector with the deko3d probe's own NRO and output directory.
    m05.RHI_LOCAL = bundle / "deko3d-rhi.nro"
    m05.RHI_SD = m10.m04.SD + "/gtavcs_deko3d_tests.nro"
    m05.RHI_OUT = m10.m04.SD + "/rhi-deko3d"
    m05.REFERENCE = bundle / "vulkan-reference"
    return m05.rhi(session, "deko3d-conformance", None)


def clock_capture(session, label):
    # Read only. Save both snapshots so sys-clk's profile, CPU, GPU and EMC can be checked over the run.
    try:
        return m10.m04.fetch(session, "/config/sys-clk/context.csv", session.evidence / f"{label}-clocks.csv")
    except (OSError, *ftplib.all_errors):
        session.say(f"{label}: sys-clk snapshot unavailable")
        return None


def stock_samples(before, after, capture):
    if not before or not after or not after.startswith(before):
        return "unverified"
    lines = before.decode("utf-8-sig", errors="replace").splitlines()
    appended = after[len(before):].decode("utf-8", errors="replace").splitlines()
    if not lines or not appended or not before.endswith(b"\n"):
        return "unverified"
    origin = re.search(r"^wall t=[\d.]+ epoch_ms=(\d+)$", capture, re.M)
    if not origin:
        return "unverified"
    try:
        epoch = int(origin[1])
        samples = [row for row in csv.DictReader([lines[0], *appended])
                   if START * 1000 <= int(row["timestamp"]) - epoch <= END * 1000]
        offsets = [START * 1000, *(int(row["timestamp"]) - epoch for row in samples), END * 1000]
        if len(samples) < 5 or any(not 0 <= b - a <= 15000 for a, b in zip(offsets, offsets[1:])):
            return "unverified"
        stock = (1020000000, 307200000, 1600000000)
        for row in samples:
            if not row["profile"].startswith("handheld"):
                return "mixed/nonstock"
            for key, expected in zip(("cpu", "gpu", "mem"), stock):
                if int(row[f"{key}_hz"]) != expected or abs(int(row[f"{key}_real_hz"]) - expected) > expected * .02:
                    return "mixed/nonstock"
    except (KeyError, TypeError, ValueError):
        return "unverified"
    return "stock"


def check_workers(log):
    # The wrapped pthread creation order in the null build. The sampler uses libnx threadCreate directly.
    order = ("[render-worker] on:", "[render-worker] GS stage on:", "[threads] created t3:",
             "[core] desktop watchdog", "[threads] created t4:", "[resources] running",
             "[threads] created t5:", "[threads] created t6:", "[threads] created t7:")
    pos = 0
    for marker in order:
        pos = log.find(marker, pos)
        if pos < 0:
            raise ValueError(f"null thread order changed at {marker}, verify game and GS IDs before sampling")
    # The main thread logs the time origin independently of t5 starting t6.
    if not log.index("[threads] created t5:") < log.find("[nxrun] wall") < pos:
        raise ValueError("unexpected null run time origin")


def check_reuse(bundle, plan, previous, probe, no_clock_log=False):
    prior = json.loads((previous / "session-plan.json").read_text())
    # A fresh null control reuses only the route and seed, never another build's worker IDs.
    expected = prior["nro_sha256"].copy()
    if probe == "null-control" and prior.get("probe") == "null-control":
        expected["matrix-game.nro"] = plan["nro_sha256"]["matrix-game.nro"]
    if expected != plan["nro_sha256"]:
        raise ValueError("previous capture uses different NROs")
    if prior.get("route_sha256", digest(ROUTE)) != plan["route_sha256"]:
        raise ValueError("previous route differs")
    if probe == "null-sample" or probe in NULL_DIAGNOSTICS:
        label = "null-control"
        tasks = json.loads((previous / "runs.json").read_text())
        if len(tasks) != 1 or tasks[0].get("probe") != label or tasks[0]["label"] != label:
            raise ValueError("null diagnostics need a clean matching null-control capture")
        if assess(previous, tasks[0])["reasons"] != ("stock clocks unverified" if no_clock_log else "") or (
                no_clock_log and tasks[0]["clock"] != "unverified"):
            raise ValueError("null control failed validation or clock evidence differs")
        cfg = (previous / f"{label}.cfg").read_text()
        if cfg != config(m10.m04.profile_of(cfg), "null", "360p", label):
            raise ValueError("unexpected null control settings")
    elif probe not in ("null-control", "gl"):
        capture = previous / "deko3d-conformance"
        transcript = (previous / "transcript.txt").read_text()
        sha = plan["nro_sha256"]["deko3d-rhi.nro"]
        if (f"deko3d-conformance: rhi tests nro sha256={sha}" not in transcript
                or not re.search(r"deko3d-conformance: summary=.*sd_matches_local=True new_crashes=\[\]", transcript)
                or "swapchain/present\tPASS\t120 presents" not in (capture / "checks.tsv").read_text().splitlines()):
            raise ValueError("missing matching deko3d conformance proof")
        result = subprocess.run([sys.executable, ROOT / "tools/rhi_compare.py", bundle / "vulkan-reference", capture],
                                capture_output=True, text=True)
        if result.returncode or not result.stdout.startswith("127 images,"):
            raise ValueError("saved deko3d readbacks failed Vulkan comparison")


def current_config():
    remote = f"{m10.m04.GAME}/userdata/nxrun.cfg"
    with m10.m04.connect() as ftp:
        listing = m10.m04.listing(ftp, f"{m10.m04.GAME}/userdata")
        if listing is None:
            raise OSError("SD unreadable, keep the configuration backup and recover before relaunch")
        current = None
        if "nxrun.cfg" in m10.m04.names(listing):
            saved = io.BytesIO()
            ftp.retrbinary(f"RETR {remote}", saved.write)
            current = saved.getvalue()
    return current


def restore_config(session, launch):
    remote = f"{m10.m04.GAME}/userdata/nxrun.cfg"
    current = current_config()
    backup = session.evidence / "original-nxrun.cfg"
    original = backup.read_bytes() if backup.exists() else None
    if current == original:
        return
    if current is not None and current != launch.read_bytes():
        raise ValueError("nxrun.cfg changed independently, preserving both copies")
    if original is None:
        with m10.m04.connect() as ftp:
            ftp.delete(remote)
    else:
        m10.m04.put(session, original, remote)
        if m10.m04.remote_sha256(remote) != digest(backup):
            raise OSError("nxrun.cfg restoration mismatch")


def read_dumps(session, label):
    log = (session.evidence / f"{label}-gtavcs.log").read_text(errors="replace")
    names = re.findall(r"^\[gs-hw\] dumped (hw_\w+\.ppm) ", log, re.M)
    for name in names:
        target = session.evidence / label / name
        if not target.exists() and not m10.m04.fetch(session, f"{m10.m04.GAME}/{name}", target):
            raise OSError(f"missing {name}, recover before relaunch")
    if "hw_display.ppm" not in names:
        raise ValueError("GS frame dump incomplete, check frame index and readback")


def run(bundle, evidence, seed_profile, rounds, probe=None, previous=None, dump_frame=None, no_clock_log=False):
    if no_clock_log and not probe:
        raise ValueError("--no-clock-log is only available for a single unranked probe")
    plan = json.loads((bundle / "plan.json").read_text())
    if plan["variants"] != VARIANTS or plan["window_seconds"] != [START, END]:
        raise ValueError("bundle does not match this runner")
    if set(plan["nro_sha256"]) != {"matrix-game.nro", "control-gl.nro", "deko3d-rhi.nro"}:
        raise ValueError("incomplete bundle checksums")
    for name, expected in plan["nro_sha256"].items():
        if digest(bundle / name) != expected:
            raise ValueError(f"checksum changed: {name}")
    if any((evidence / name).exists() for name in ("runs.json", "session-plan.json", "original-nxrun.cfg")):
        raise ValueError("use a fresh evidence directory to preserve earlier captures")
    if probe:
        check_reuse(bundle, plan, previous, probe, no_clock_log)
    session = m10.m04.Session(evidence)
    if not m10.m04.preflight(session):
        return False
    if no_clock_log:
        with m10.m04.connect() as ftp:
            folders = m10.m04.names(m10.m04.listing(ftp, "/config"))
            if "sphaira" not in folders or "sys-clk" in folders:
                raise ValueError("expected readable /config with sphaira and no sys-clk")
        session.say("Diagnostic only. No sys-clk directory, clocks unverified.")
    files = get_seed(seed_profile)
    seed = {name: hashlib.sha256(data).hexdigest() for name, data in sorted(files.items())}
    if probe and seed != json.loads((previous / "seed-hashes.json").read_text()):
        raise ValueError("post-Soldier test card differs from previous capture")
    evidence.joinpath("seed-hashes.json").write_text(json.dumps(seed, indent=2) + "\n")
    route = (bundle / "city.txt").read_bytes()
    if hashlib.sha256(route).hexdigest() != plan["route_sha256"]:
        raise ValueError("the city route changed since the bundle was prepared")
    session_id = datetime.now(timezone.utc).strftime("%y%m%d%H%M%S")
    if dump_frame and re.search(r"/hw_\w+\.ppm\t", (evidence / "sd-tree-preflight.txt").read_text(), re.I):
        raise ValueError("preserve and move previous hw_*.ppm files out of gamefolder first")
    original = current_config()
    old_nro = os.environ.get("NX_NRO")
    old_local = m10.m04.NRO_LOCAL
    old_sd = m10.m04.NRO_SD
    old_shots = m10.m06.SHOTS
    results = []
    active = None
    if probe:
        backend = "null" if probe.startswith("null-") else "opengl" if probe == "gl" else "deko3d"
        tasks = [(probe, backend, "540p" if probe == "540p" else "360p", 1)]
    else:
        tasks = tasks_for(rounds)
    (evidence / "session-plan.json").write_text(json.dumps({
        "rounds": 1 if probe else rounds, "nro_sha256": plan["nro_sha256"], "route_sha256": plan["route_sha256"],
        "launches": len(tasks), "probe": probe, "reuse": str(previous) if previous else None,
        "original_config": hashlib.sha256(original).hexdigest() if original is not None else None,
        "no_clock_log": no_clock_log,
    }, indent=2) + "\n")
    if original is not None:
        (evidence / "original-nxrun.cfg").write_bytes(original)
    try:
        try:
            conformance = True if probe else run_conformance(session, bundle)
        except (OSError, *ftplib.all_errors) as error:
            session.say(f"deko3d conformance readback failed: {error}")
            conformance = False
        if not conformance:
            return False
        m10.m04.NRO_SD = m10.m04.SD + "/gtavcs-m10-matrix.nro"
        m10.m06.SHOTS = evidence / "screenshots"
        for label, backend, variant, repeat in tasks:
            if not m10.wait_ftp(session, 20):
                session.say("Console FTP did not return. The remaining captures stay pending.")
                break
            profile = f"m10-{session_id}-{label.replace('opengl', 'gl', 1)}"
            if not SAFE_PROFILE.fullmatch(profile):
                raise ValueError(f"invalid generated profile {profile}")
            launch = evidence / f"{label}.cfg"
            launch.write_text(config(profile, backend, variant, probe, dump_frame))
            before = None if no_clock_log else clock_capture(session, f"{label}-before")
            if not before and not no_clock_log:
                session.say("No readable clock log. Pausing before launch.")
                break
            stage_seed(profile, files)
            m10.m04.put(session, route, f"{m10.m04.GAME}/userdata/tests/{profile}/city.txt")
            os.environ["NX_NRO"] = str(bundle / ("matrix-game.nro" if repeat else "control-gl.nro"))
            active = launch
            try:
                ok = m10.m06.game(session, launch, label, None, True)
            except (OSError, *ftplib.all_errors) as error:
                session.say(f"{label}: {error}")
                ok = False
            after = None if no_clock_log else clock_capture(session, f"{label}-after")
            rig = evidence / f"{label}-results.txt"
            capture = rig.read_text(errors="replace") if rig.is_file() else ""
            results.append({"label": label, "backend": backend, "variant": variant, "round": repeat,
                            "launch_ok": ok, "clock": stock_samples(before, after, capture),
                            "rhi_ok": conformance if backend == "deko3d" else True})
            if probe:
                results[-1]["probe"] = probe
            pending = evidence / "runs.tmp"
            pending.write_text(json.dumps(results, indent=2) + "\n")
            pending.replace(evidence / "runs.json")
            if dump_frame and ok:
                read_dumps(session, label)
            try:
                if not ok or (not after and not no_clock_log) or not m10.route(session, label, START, END):
                    session.say("Incomplete capture. Recover it before another launch.")
                    break
                if probe:
                    m10.cadence(session, label, START, END)
                if len(results) < len(tasks) and assess(evidence, results[-1])["reasons"]:
                    session.say("Capture rejected. Inspect the report before another launch.")
                    break
            except (OSError, KeyError, ValueError, zlib.error) as error:
                session.say(f"{label}: could not summarize telemetry ({error})")
                break
    finally:
        m10.m04.NRO_LOCAL = old_local
        m10.m04.NRO_SD = old_sd
        m10.m06.SHOTS = old_shots
        if old_nro is None:
            os.environ.pop("NX_NRO", None)
        else:
            os.environ["NX_NRO"] = old_nro
        if active is not None:
            restore_config(session, active)
    reports = compare(evidence) if results else []
    return len(reports) == len(tasks) and all(not row["reasons"] for row in reports)


def recover(evidence):
    """Collect the interrupted launch without sending an NRO or overwriting a saved capture."""
    plan = json.loads((evidence / "session-plan.json").read_text())
    tasks = json.loads((evidence / "runs.json").read_text())
    if "original_config" not in plan or not tasks:
        raise ValueError("recovery requires a launch and configuration record from this runner")
    task = tasks[-1]
    label = task["label"]
    if label not in PROBES and label not in {t[0] for t in tasks_for(2)}:
        raise ValueError("unexpected launch label")
    launch = evidence / f"{label}.cfg"
    profile = m10.m04.profile_of(launch.read_text())
    backup = evidence / "original-nxrun.cfg"
    if not SAFE_PROFILE.fullmatch(profile) or plan["original_config"] != (digest(backup) if backup.exists() else None):
        raise ValueError("invalid test profile or missing/changed configuration backup")
    session = m10.m04.Session(evidence)
    restore_config(session, launch)
    binary = "matrix-game.nro" if task["round"] else "control-gl.nro"
    if m10.m04.remote_sha256(m10.m04.SD + "/gtavcs-m10-matrix.nro") != plan["nro_sha256"][binary]:
        raise ValueError("SD binary differs from interrupted run")
    root = f"{m10.m04.GAME}/userdata/tests/{profile}"
    folder = evidence / label
    shots = evidence / "screenshots" / label
    log = evidence / f"{label}-gtavcs.log"
    rig = evidence / f"{label}-results.txt"
    files = [(f"{m10.m04.GAME}/gtavcs.log", log), (f"{root}/nxrun-results.txt", rig), (f"{root}/perf.csv", folder / "perf.csv")]
    if label == "null-sample":
        files.append((f"{root}/samples.txt", folder / "samples.txt"))
    if task["backend"] != "null":
        files += [(f"{root}/{name}", shots / name) for name in ("route-120.png", "route-160.png")]
        if task.get("probe"):
            files.append((f"{root}/scene.png", shots / "scene.png"))
        files.append((f"{root}/gpu.csv", folder / "gpu.csv"))
        if task["round"]:
            files.append((f"{root}/presents.csv", folder / "presents.csv"))
    for remote, path in files:
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists() and not m10.m04.fetch(session, remote, path):
            raise OSError(f"unable to recover {path.name}")
    data = log.read_text(errors="replace")
    capture = rig.read_text(errors="replace")
    if not all(f'profile="{profile}"' in text for text in (data, capture)):
        raise ValueError("capture belongs to another profile")
    if "env PS2X_HW_DUMP=" in launch.read_text():
        read_dumps(session, label)
    if plan.get("no_clock_log") and task.get("probe"):
        task["clock"] = "unverified"
    else:
        before = (evidence / f"{label}-before-clocks.csv").read_bytes()
        after = clock_capture(session, f"{label}-recovered")
        task["clock"] = stock_samples(before, after, capture)
    crashes = m10.m04.crash_list(session, f"crash-after-{label}-recovered.txt")
    task["launch_ok"] = ("[shutdown] core, context, window and SDL closed" in data and
                         crashes == set(filter(None, (evidence / f"crash-before-{label}.txt").read_text().splitlines())))
    report = assess(evidence, task)
    if report["reasons"] and not (plan.get("no_clock_log") and report["reasons"] == "stock clocks unverified"):
        raise ValueError(report["reasons"])
    pending = evidence / "runs.tmp"
    pending.write_text(json.dumps(tasks, indent=2) + "\n")
    pending.replace(evidence / "runs.json")
    m10.route(session, label, START, END)
    m10.cadence(session, label, START, END)
    compare(evidence)


def check_probe(evidence, task, log, results):
    probe = task["probe"]
    folder = evidence / task["label"]
    if set(re.findall(r"operation_mode=(\w+)", results)) != {"handheld"}:
        raise ValueError("handheld operation unverified")
    frame = "960x540" if probe == "540p" else "640x360"
    if not all(f"[core] env {s}\n" in log for s in (f"PS2X_HW_FRAME={frame}", "PS2X_HW_SCALE=0", "VCS_FPS=60")):
        raise ValueError("probe settings unverified")
    if probe == "540p" and not re.search(r"^\[gs-hw\] target fbp 140: .*texels \(scale 1\.50 x 1\.21,", log, re.M):
        raise ValueError("540p frame target scale unverified")
    if task["backend"] == "null":
        check_workers(log)
        if "post waits " not in log or "GS stage drains " not in log:
            raise ValueError("missing worker queue statistics")
        if probe in NULL_DIAGNOSTICS:
            if not all(f"[core] env {k}={v}\n" in log for k, v in NULL_DIAGNOSTICS[probe].items()):
                raise ValueError("missing null diagnostic settings")
            if probe == "null-stalls" and "[timing] WaitVBlank callers:" not in log:
                raise ValueError("missing timing diagnostics")
        if probe != "null-sample":
            if "[sampler]" in log:
                raise ValueError("unexpected sampler in null run")
            return
        lines = (folder / "samples.txt").read_text().splitlines()
        header = re.fullmatch(r"# threads 2 hz 500 from 95 to 155 samples (\d+) failed 0 dropped 0 anchor [0-9a-f]+",
                              lines[0]) if lines else None
        counts = {"t4": 0, "t6": 0}
        for line in lines[1:]:
            if not re.fullmatch(r"[1-9]\d* [0-9a-f]+ [0-9a-f]+ t[46]", line):
                raise ValueError("invalid sample record")
            count, _, _, thread = line.split()
            counts[thread] += int(count)
        if not header or counts["t4"] != counts["t6"] or not counts["t4"] or sum(counts.values()) != int(header[1]):
            raise ValueError("incomplete game/GS samples or sampler losses")
    else:
        effect = "bc" if probe in ("gl", "540p") else probe
        if f"[core] post effects native: {effect} " not in log:
            raise ValueError("unexpected post-effects path")
        if not any(float(t) == 175 and float(d) == 2200 and int(n) > 0
                   for t, _, d, _, n in CRUISE.findall(results)):
            raise ValueError("fixed scene not reached")
        if not any(float(t) == 175 and outdoor(info) for t, info in CAMERA.findall(results)):
            raise ValueError("fixed camera not behind vehicle outdoors")
        scene = evidence / "screenshots" / task["label"] / "scene.png"
        if not valid_picture(scene):
            raise ValueError("fixed scene readback failed")
        if "[core] env PS2X_HW_DUMP=" in log and not (folder / "hw_display.ppm").is_file():
            raise ValueError("missing GS dump")


def outdoor(line):
    return "state driving" in line and "mode 18 behind vehicle" in line and "area 0 (outdoors)" in line


def valid_picture(path):
    if not path.is_file():
        return False
    width, height, pixels = m10.m09.read_png(str(path))
    colors = {row[i:i + 3] for row in pixels[::16] for i in range(0, len(row), 48)}
    return (width, height) == (1280, 720) and len(colors) >= 32


def assess(evidence, task):
    label = task["label"]
    result = dict(task)
    reasons = []
    bare = evidence / label
    game_log = evidence / f"{label}-gtavcs.log"
    if not game_log.exists():
        game_log = evidence / f"{label}-gtavcs.txt"
    log = game_log.read_text(errors="replace") if game_log.exists() else ""
    rig = evidence / f"{label}-results.txt"
    results = rig.read_text(errors="replace") if rig.exists() else ""
    if not task["launch_ok"]:
        reasons.append("launch/readback failed")
    if not task["rhi_ok"]:
        reasons.append("deko3d conformance failed")
    backend = LOG_BACKEND.findall(log)
    if not backend or set(x.lower() for x in backend) != {task["backend"]}:
        reasons.append("unexpected backend")
    modes = re.findall(r"^\[video\] output (\d+x\d+) on ", log, re.M)
    if not modes or set(modes) != {"1280x720"}:
        reasons.append("handheld output unverified")
    if re.search(r"\[lifecycle\] (?:confirmed suspension_ns=|resume=\d+ .* focus=0)", log):
        reasons.append("run left the foreground")
    if task["round"] and task["clock"] != "stock":
        reasons.append("stock clocks unverified")
    checkpoints = [(float(t), line) for t, line in CAMERA.findall(results) if START <= float(t) <= END]
    if len(checkpoints) < 5 or not all(outdoor(line) for _, line in checkpoints):
        reasons.append("outdoor route unverified")
    distances = [float(distance) for t, _, distance, _, _ in CRUISE.findall(results) if 60 <= float(t) <= END]
    if task.get("probe"):
        try:
            check_probe(evidence, task, log, results)
        except (OSError, ValueError, zlib.error) as error:
            reasons.append(f"probe invalid ({error})")
        if [t for t, _ in checkpoints] != list(range(95, 156, 10)):
            reasons.append("missing camera checkpoint")
        status = [(float(t), float(d), int(n)) for t, _, d, _, n in CRUISE.findall(results) if START <= float(t) <= END]
        if [t for t, _, _ in status] != [START, 120, END] or any(
                b <= a or j <= i for (_, a, i), (_, b, j) in zip(status, status[1:])):
            reasons.append("cruise stalled in measurement window")
        distances = [d for _, d, _ in status]
    if len(distances) < 2 or distances[-1] - distances[0] < 1000:
        reasons.append("cruise did not advance")
    if len(distances) >= 2:
        result["cruise_distance_m"] = round(distances[-1] - distances[0], 1)
    if re.search(r"gl errors [1-9]\d*|deko3d: .*failed|\[fault\]", log):
        reasons.append("renderer error or fault")
    if task["backend"] != "null":
        screenshots = evidence / "screenshots" / label
        pictures = []
        for name in ("route-120.png", "route-160.png"):
            path = screenshots / name
            if valid_picture(path):
                pictures.append(digest(path))
        if len(set(pictures)) != 2:
            reasons.append("outdoor captures missing, blank or identical")
    rows = m10.rows(bare / "perf.csv")
    times = [float(row["t_s"]) for row in rows]
    window = [row for row, t in zip(rows, times) if START <= t <= END]
    # perf.csv rounds timestamps to 0.1 ms. Consecutive rows can have the same timestamp.
    if not times or times[0] > START or times[-1] < END or not window or any(not a <= b for a, b in zip(times, times[1:])):
        reasons.append("incomplete frame window")
    elif task.get("probe") and any(abs((b - a) * 1000 - float(row["frame_ms"])) > .11
                                   for a, b, row in zip(times, times[1:], rows[1:]) if b >= START and a <= END):
        reasons.append("gap in frame window")
    else:
        frames = [float(row["frame_ms"]) for row in window]
        if any(not 0 < frame < float("inf") for frame in frames):
            reasons.append("invalid frame times")
        else:
            result.update(fps=len(frames) / (END - START), median_ms=statistics.median(frames), p95_ms=m10.pct(frames, .95),
                          underruns=sum(int(row.get("underruns") or 0) for row in window))
            result["over_30"] = sum(ms > BUDGET for ms in frames)
            for phase in ("game", "render", "host", "wait", "iop"):
                samples = [float(row[f"{phase}_ms"]) for row in window if row.get(f"{phase}_ms")]
                if samples and all(0 <= ms < float("inf") for ms in samples):
                    result[f"{phase}_p95_ms"] = m10.pct(samples, .95)
            if result["underruns"]:
                reasons.append("audio underruns")
    presents = m10.rows(bare / "presents.csv")
    present_times = [float(row["t_s"]) for row in presents]
    if present_times and present_times[0] <= START <= END <= present_times[-1] and all(
        a <= b for a, b in zip(present_times, present_times[1:])
    ):
        updated = [t for row, t in zip(presents, present_times) if int(row["gs_frames_taken"]) and START <= t <= END]
        if len(updated) >= 2:
            result["gs_update_fps"] = len(updated) / (END - START)
            result["gs_update_p95_ms"] = m10.pct([(b - a) * 1000 for a, b in zip(updated, updated[1:])], .95)
    if task["round"] and task["backend"] != "null" and "gs_update_fps" not in result:
        reasons.append("GS-updated present telemetry missing")
    gpu = [float(row["gpu_ms"]) for row in m10.rows(bare / "gpu.csv")]
    if gpu:
        result["gpu_p95_whole_run_ms"] = m10.pct(gpu, .95)
    elif task.get("probe") and task["backend"] != "null":
        reasons.append("GPU timing missing")
    result["reasons"] = "; ".join(reasons)
    return result


def compare(evidence):
    tasks = json.loads((evidence / "runs.json").read_text())
    plan = json.loads((evidence / "session-plan.json").read_text())
    reports = []
    for task in tasks:
        try:
            reports.append(assess(evidence, task))
        except (OSError, KeyError, ValueError, zlib.error) as error:
            reports.append(dict(task, reasons=f"capture invalid ({error})"))
    (evidence / "matrix-results.json").write_text(json.dumps(reports, indent=2) + "\n")
    columns = ["label", "backend", "variant", "round", "fps", "median_ms", "p95_ms", "over_30", "gs_update_fps", "gs_update_p95_ms",
               "game_p95_ms", "render_p95_ms", "host_p95_ms", "wait_p95_ms", "iop_p95_ms",
               "gpu_p95_whole_run_ms", "underruns", "cruise_distance_m", "clock", "reasons"]
    with (evidence / "matrix-results.csv").open("w", newline="") as file:
        writer = csv.DictWriter(file, columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(reports)
    groups = {}
    for row in reports:
        if row["round"] and row["backend"] != "null":
            groups.setdefault((row["backend"], row["variant"]), []).append(row)
    expected_rounds = set(range(1, plan["rounds"] + 1))
    ranked = []
    for (backend, variant), rows in groups.items():
        if len(rows) < 2 or {row["round"] for row in rows} != expected_rounds or any(row["reasons"] for row in rows):
            continue
        fps = min(row["fps"] for row in rows)
        p95 = max(row["p95_ms"] for row in rows)
        update = min(row["gs_update_fps"] for row in rows)
        update_p95 = max(row["gs_update_p95_ms"] for row in rows)
        ranked.append((min(fps, update) >= 30 and max(p95, update_p95) <= BUDGET, min(fps, update), max(p95, update_p95), backend, variant))
    ranked.sort(key=lambda row: (not row[0], -row[1], row[2]))
    lines = [f"Handheld matrix, {len(reports)}/{plan['launches']} launches captured. "
             "Ranking uses the lower of game-frame and GS-updated present rate."]
    for hit, fps, p95, backend, variant in ranked:
        lines.append(f"{backend} {variant}: worst repeat {fps:.2f} fps / {p95:.2f} ms p95"
                     + (" (30 fps timing target met)" if hit else ""))
    if not ranked:
        lines.append("No route has two comparable stock-clock, in-game captures yet.")
    null_runs = [row for row in reports if row["backend"] == "null"]
    if null_runs:
        lines.append("Null renderer control (game timing with the blank-display path):")
        for row in null_runs:
            label = row["label"]
            if row["reasons"]:
                lines.append(f"{label}: {row['reasons']}")
                continue
            lines.append(f"{label}: {row['fps']:.2f} game fps / {row['p95_ms']:.2f} ms frame p95")
        eligible = [row for row in null_runs if not row["reasons"]]
        if len(eligible) >= 2 and all(row["fps"] < 30 or row["p95_ms"] > BUDGET for row in eligible):
            lines.append("Both null runs missed the timing target. Check game-thread and GS CPU timing before further GPU tuning.")
    text = "\n".join(lines) + "\n"
    (evidence / "matrix-ranking.txt").write_text(text)
    print(text, end="")
    return reports


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    prep = sub.add_parser("prepare")
    prep.add_argument("bundle", type=Path)
    prep.add_argument("--game", type=Path, default=ROOT / "build/m04/private/gtavcs.nro")
    prep.add_argument("--control", type=Path, default=MEST / "deko3d-matrix/control/gtavcs.nro")
    prep.add_argument("--rhi", type=Path, default=ROOT / "build/m05/rhi-tests/gtavcs_deko3d_tests.nro")
    prep.add_argument("--reference", type=Path, default=MEST / "fps30-baseline/vulkan_hw")
    execute = sub.add_parser("run")
    execute.add_argument("bundle", type=Path)
    execute.add_argument("evidence", type=Path)
    execute.add_argument("--seed-profile", default="m10-soldier-native-720p")
    execute.add_argument("--rounds", type=int, choices=(1, 2), default=2)
    execute.add_argument("--probe", choices=PROBES, help="one seeded launch with --reuse (540p or 360p)")
    execute.add_argument("--no-clock-log", action="store_true",
                         help="one unranked diagnostic probe on a card without sys-clk, always fails stock validation")
    execute.add_argument("--reuse", type=Path, help="matching matrix evidence, or null-control evidence for worker and pacing probes")
    execute.add_argument("--dump-frame", type=int, help="GS frame number for a separate effects diagnostic")
    report = sub.add_parser("compare")
    report.add_argument("evidence", type=Path)
    recovery = sub.add_parser("recover", help="read back the last interrupted launch before resuming")
    recovery.add_argument("evidence", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "prepare":
            prepare(args.bundle.resolve(), args.game, args.control, args.rhi, args.reference)
        elif args.command == "run":
            if bool(args.probe) != bool(args.reuse):
                parser.error("--probe and --reuse must be used together")
            if args.dump_frame is not None and (args.probe not in ("bc", "b", "c", "0", "gl") or args.dump_frame <= 0):
                parser.error("--dump-frame needs a rendered probe and a positive frame index")
            return 0 if run(args.bundle.resolve(), args.evidence.resolve(), args.seed_profile, args.rounds,
                            args.probe, args.reuse and args.reuse.resolve(), args.dump_frame, args.no_clock_log) else 1
        elif args.command == "recover":
            recover(args.evidence.resolve())
        else:
            compare(args.evidence)
    except (OSError, ValueError, *ftplib.all_errors) as error:
        print(f"matrix: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
