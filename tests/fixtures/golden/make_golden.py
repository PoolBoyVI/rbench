# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""Writes the golden run folder tests/fixtures/golden/run/: a constructed run whose figures were worked out by hand
(expected.json, with the working) before any code computed them. Nothing in it comes from a real run.

    python -I tests/fixtures/golden/make_golden.py [folder]      (default: the run folder beside this file)

The data is chosen so that every figure is exact in binary floating point or a single correctly rounded division:
a 10 MHz counter, frame times in whole milliseconds, windows a whole number of 1/64 s long.

Timeline (ticks of 10 MHz from BASE; 1 ms = 10,000 ticks):
  pass 1  zone 1  warm lap   flight 3.0 s, 1.0 s window: 70 x 10 ms and one 300 ms frame, presents on both marks
  pass 2  zone 1  measured   flight 8.0 s, 2.0 s window: the 100 frame times of ZONE_1, presents on both marks
  pass 3  zone 2  measured   flight 14.0 s, 12.515625 s window: the 1,250 frame times of ZONE_2, the first present
                             78,125 ticks (1/128 s) after the start mark, the last as long before the end mark
Outside the windows the runner presents every 16 ms. Another process presents inside every window and the runner
presents twice on a second swap chain before pass 3 (outside every window): the reader must leave both out.
"""
import json
import os
import random
import sys

HZ = 10_000_000
MS = HZ // 1000
BASE = 40_000_000_000
PID = 4321
OTHER_PID = 7788
CHAIN = "0x000001F4C0DE0010"
OTHER_CHAIN = "0x000001F4C0DE0020"
APP = "alder.exe"
OUTSIDE_MS = 16
HEADER = ("Application,ProcessID,SwapChainAddress,Runtime,SyncInterval,PresentFlags,Dropped,TimeInSeconds,"
          "msInPresentAPI,msBetweenPresents,AllowsTearing,PresentMode,msUntilRenderComplete,msUntilDisplayed,"
          "msBetweenDisplayChange,msFlipDelay,msUntilRenderStart,msGPUActive,msSinceInput,QPCTime")

WARM = [10] * 70 + [300]
ZONE_1 = [15] * 80 + [20] * 15 + [50] * 3 + [150] + [200]
ZONE_2 = [8] * 716 + [12] * 521 + [24] * 10 + [30] + [100] + [150]
# (pass, zone, name, measured, planned seconds, flight start, window ticks, lead ticks, frame times)
PASSES = (
    (1, 1, "harbour", False, 1.0, BASE + 3 * HZ, HZ, 0, WARM),
    (2, 1, "harbour", True, 2.0, BASE + 8 * HZ, 2 * HZ, 0, ZONE_1),
    (3, 2, "ridge", True, 12.5, BASE + 14 * HZ, 125_156_250, 78_125, ZONE_2),
)


def arranged(frames, seed):
    """The frame times in a fixed, mixed order (the order does not change a figure: they are sorted first)."""
    order = list(frames)
    random.Random(seed).shuffle(order)
    return order


def present_stamps():
    """[(stamp, process, chain)] of every present, ascending."""
    runner = []
    for number, _zone, _name, _measured, _seconds, start, length, lead, frames in PASSES:
        stamp = start + lead
        window = [stamp]
        for value in arranged(frames, 2026 + number):
            stamp += value * MS
            window.append(stamp)
        assert window[-1] == start + length - lead, (number, window[-1] - start)
        runner.append((start, window))
    stamps = []
    cursor = BASE
    for start, window in runner:
        while cursor < start - 4 * MS:
            stamps.append(cursor)
            cursor += OUTSIDE_MS * MS
        stamps.extend(window)
        cursor = window[-1] + OUTSIDE_MS * MS
    end = PASSES[-1][5] + PASSES[-1][6] + HZ // 2
    while cursor <= end:
        stamps.append(cursor)
        cursor += OUTSIDE_MS * MS
    rows = [(stamp, PID, CHAIN) for stamp in stamps]
    for _number, _zone, _name, _measured, _seconds, start, length, _lead, _frames in PASSES:
        rows += [(start + offset, OTHER_PID, "0x000002A0B0B00010") for offset in (3 * MS + 7, length // 2 + 11)]
    rows += [(PASSES[2][5] - offset, PID, OTHER_CHAIN) for offset in (2 * HZ + 13, HZ + 17)]
    rows.sort()
    return rows


def capture_text():
    lines = [HEADER]
    previous = {}
    for stamp, pid, chain in present_stamps():
        key = (pid, chain)
        before = previous.get(key)
        between = "%.4f" % ((stamp - before) / MS) if before is not None else "16.0000"
        previous[key] = stamp
        app = APP if pid == PID else "explorer.exe"
        mode = "Hardware: Independent Flip" if chain == CHAIN else "Composed: Flip"
        lines.append("%s,%d,%s,DXGI,0,0,0,%.7f,0.2500,%s,1,%s,1.0000,2.0000,%s,0.0000,0.1000,4.0000,0.0000,%d"
                     % (app, pid, chain, (stamp - BASE) / HZ, between, mode, between, stamp))
    return "\r\n".join(lines) + "\r\n"


def event(kind, name, ticks):
    return {"event": kind, "name": name, "qpc_ticks": ticks, "qpc_hz": HZ, "position": [100.0, 200.0, 30.0],
            "yaw_deg": 90.0, "hour": 12}


def events():
    out = [event("anchor", "player", BASE + HZ // 2)]
    for number, _zone, _name, _measured, _seconds, start, length, _lead, _frames in PASSES:
        out += [event("pass", str(number), start - 2 * HZ), event("setup", "teleport", start - 2 * HZ + 1000),
                event("phase", "warmup", start - HZ), event("phase", "flight", start),
                event("checkpoint", "quarter", start + length // 4), event("checkpoint", "half", start + length // 2),
                event("checkpoint", "three_quarters", start + 3 * length // 4), event("finish", "flyover", start + length)]
    out.append(event("finish", "session", out[-1]["qpc_ticks"] + HZ // 10))
    return out


def run_record():
    return {
        "id": "golden-constructed",
        "constructed": "a constructed run for the golden figures of tests/test_stats.py; no real run",
        "runner": {"name": "alder", "process_id": PID},
        "qpc_hz": HZ,
        "passes": [{"pass": number, "zone": zone, "name": name, "seconds": seconds, "measured": measured}
                   for number, zone, name, measured, seconds, _start, _length, _lead, _frames in PASSES],
        "capture": {"tool": "PresentMon 2.6.1", "csv": "presentmon-frames.csv", "csv_exists": True, "capture_exit": 0,
                    "stop_exit": 0, "events_lost": 0, "buffers_lost": 0, "realtime_buffers_lost": 0, "stderr": ""},
    }


def write(folder):
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "run.json"), "w", encoding="utf-8", newline="\n") as handle:
        json.dump(run_record(), handle, indent=2)
        handle.write("\n")
    with open(os.path.join(folder, "scenario.jsonl"), "w", encoding="utf-8", newline="\n") as handle:
        for item in events():
            handle.write(json.dumps(item, separators=(",", ":")) + "\n")
    with open(os.path.join(folder, "presentmon-frames.csv"), "w", encoding="utf-8", newline="") as handle:
        handle.write(capture_text())


if __name__ == "__main__":
    write(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "run"))
