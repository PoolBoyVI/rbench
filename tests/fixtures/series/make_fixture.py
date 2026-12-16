# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""Writes the synthetic run folder of the frame-series tests (design 7.3.8 frame buckets, WP-R acceptance 5).

Zone 1 (6 s) has a present every 25 ms with one long frame of 120 ms; zone 2 (3 s) one every 40 ms with one of 150 ms.
The capture is in PresentMon's file format, written by tests/test_analyse.py's helpers; run.json holds only what
series.py reads. There is no results.json: the windows come from the plugin's events.

    python -I tests/fixtures/series/make_fixture.py [target folder]
"""
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(HERE))))
sys.dont_write_bytecode = True

import test_analyse  # noqa: E402

RUN_ID = "20261107T090000Z-vodka-a"
ZONES = ((1, "island-road", 6.0), (2, "downtown", 3.0))


def write(target=HERE):
    """Write the run folder below target and return its path."""
    scratch = tempfile.mkdtemp(prefix="rbench-series-")
    try:
        built, info = test_analyse.build_run(scratch, run_id=RUN_ID, zones=ZONES, step_ticks=(250_000, 400_000),
                                             hitches={1: (40, 1_200_000), 2: (20, 1_500_000)})
        folder = os.path.join(target, RUN_ID)
        os.makedirs(folder, exist_ok=True)
        shutil.copyfile(os.path.join(built, "scenario.jsonl"), os.path.join(folder, "scenario.jsonl"))
        # Only the presents near the two windows are kept: the others make the file large and change nothing.
        margin = test_analyse.HZ // 10
        spans = [(start - margin, end + margin) for start, end in info["windows"].values()]
        with open(os.path.join(built, "presentmon-frames.csv"), "rb") as handle:
            lines = handle.read().split(b"\r\n")
        kept = [lines[0]] + [line for line in lines[1:] if line and any(
            low <= int(line.rsplit(b",", 1)[1]) <= high for low, high in spans)]
        with open(os.path.join(folder, "presentmon-frames.csv"), "wb") as handle:
            handle.write(b"\r\n".join(kept) + b"\r\n")
        record = {"schema": "rbench-run-1", "id": RUN_ID, "created_utc": "2026-11-07T09:00:00Z",
                  "runner": {"name": "vodka", "exe_name": "vodka.exe", "process_id": info["run"]["runner"]["process_id"]},
                  "passes": info["passes"], "qpc_hz": test_analyse.HZ, "status": "complete"}
        with open(os.path.join(folder, "run.json"), "w", encoding="utf-8", newline="\n") as handle:
            json.dump(record, handle, indent=1, sort_keys=True)
            handle.write("\n")
        return folder
    finally:
        shutil.rmtree(scratch, True)


if __name__ == "__main__":
    print(write(sys.argv[1] if len(sys.argv) > 1 else HERE))
