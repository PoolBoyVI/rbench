# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""Reader for the PresentMon 2.6.1 capture file (--v1_metrics --qpc_time).

It applies the reading rules of the wrapper specification: exact header, 20
fields in every row, only the runner's process, the swap chain with the most
presents, strictly increasing stamps, and msBetweenPresents as a cross-check
of the stamps. It never raises on a damaged file: what is wrong is said in
the returned health record.
"""
import csv
import ctypes
import os

V1_HEADER = (
    "Application,ProcessID,SwapChainAddress,Runtime,SyncInterval,PresentFlags,Dropped,TimeInSeconds,"
    "msInPresentAPI,msBetweenPresents,AllowsTearing,PresentMode,msUntilRenderComplete,msUntilDisplayed,"
    "msBetweenDisplayChange,msFlipDelay,msUntilRenderStart,msGPUActive,msSinceInput,QPCTime"
).split(",")
_COLUMN = {name: index for index, name in enumerate(V1_HEADER)}
CONSISTENCY_TOLERANCE_MS = 0.001


def local_qpc_hz():
    value = ctypes.c_longlong(0)
    ctypes.windll.kernel32.QueryPerformanceFrequency(ctypes.byref(value))
    return value.value


def _empty(health):
    return {
        "qpc": [], "ms_in_present": [], "ms_gpu_active": [], "dropped": [], "present_mode": [],
        "allows_tearing": [], "ms_between_presents": [], "sync_interval": [], "present_flags": [],
        "other_swap_chain_qpc": [], "swap_chains": {}, "chosen_swap_chain": None, "health": health,
    }


# The parallel lists of read_presentmon_csv, one value per row of the chosen swap chain.
_ROW_LISTS = ("qpc", "ms_in_present", "ms_gpu_active", "dropped", "present_mode", "allows_tearing",
              "ms_between_presents", "sync_interval", "present_flags")


def _ends_with_line_break(path):
    with open(path, "rb") as handle:
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            return True
        handle.seek(-1, os.SEEK_END)
        return handle.read(1) == b"\n"


def read_presentmon_csv(path, process_id, qpc_hz=None, needed_from=None):
    """Read presentmon-frames.csv.

    process_id is the runner's own process id; with None the process with the
    most rows is taken and the health record says so. qpc_hz is the counter
    frequency the stamps were taken with (run.json); with None the frequency of
    this PC is read. needed_from is the stamp of the first flight's start: rows
    that are out of order wholly before it (the game was still loading and the way
    its frames reach the screen changed) are left out with all rows before them.

    Returns {"qpc", "ms_in_present", "ms_gpu_active", "dropped", "present_mode",
    "allows_tearing", "ms_between_presents", "sync_interval", "present_flags"}:
    parallel lists for the chosen swap chain in file order; "other_swap_chain_qpc":
    stamps of the same process on its other swap chains; "swap_chains":
    {address: rows} of the process; "chosen_swap_chain"; "health".

    health["usable"] is False when no frame time may be taken from the file.
    """
    health = {
        "file_exists": False, "header_ok": False, "rows_total": 0, "rows": 0,
        "short_rows": 0, "truncated_last_row": False, "bad_rows": 0,
        "process_id": process_id, "process_id_given": process_id is not None,
        "process_ids": {}, "process_rows": 0, "applications": [],
        "swap_chains": 0, "rows_without_swap_chain": 0, "rows_other_swap_chains": 0,
        "qpc_monotonic": True, "qpc_not_increasing_rows": 0, "qpc_first_not_increasing_row": None,
        "ms_between_presents_consistent": True, "ms_between_presents_bad_rows": 0,
        "ms_between_presents_worst_ms": 0.0,
        "first_qpc": None, "last_qpc": None, "qpc_hz": qpc_hz,
        "rows_left_out_before_flights": 0,
        "usable": False, "problems": [],
    }
    problems = health["problems"]
    out = _empty(health)
    if not os.path.isfile(path):
        problems.append("the capture file %s does not exist: the runner never presented, or the capture did not run"
                        % os.path.basename(path))
        return out
    health["file_exists"] = True
    if not qpc_hz:
        qpc_hz = local_qpc_hz()
        health["qpc_hz"] = qpc_hz
    try:
        complete_end = _ends_with_line_break(path)
        with open(path, "r", encoding="utf-8-sig", errors="replace", newline="") as handle:
            rows = list(csv.reader(handle))
    except (OSError, csv.Error) as error:
        problems.append("the capture file cannot be read: %s" % error)
        return out
    if not rows:
        problems.append("the capture file is empty")
        return out
    if rows[0] != V1_HEADER:
        problems.append("the capture file does not have the header of PresentMon 2.6.1 --v1_metrics --qpc_time "
                        "(%d columns found, 20 expected): another version or another mode" % len(rows[0]))
        return out
    health["header_ok"] = True
    rows = rows[1:]
    if rows and not complete_end:
        # A kill cuts the file anywhere, also inside the last field of a row with 20 fields.
        rows.pop()
        health["truncated_last_row"] = True
        problems.append("the file does not end with a line break: PresentMon was killed, the last row was left out "
                        "and up to a second of frames before it is missing")
    health["rows_total"] = len(rows)

    c_pid, c_chain, c_qpc = _COLUMN["ProcessID"], _COLUMN["SwapChainAddress"], _COLUMN["QPCTime"]
    parsed = []
    pids = {}
    for row in rows:
        if len(row) != len(V1_HEADER):
            health["short_rows"] += 1
            continue
        try:
            record = (
                int(row[c_pid]), int(row[c_chain], 16), int(row[c_qpc]),
                float(row[_COLUMN["msInPresentAPI"]]), float(row[_COLUMN["msGPUActive"]]),
                int(row[_COLUMN["Dropped"]]), row[_COLUMN["PresentMode"]], int(row[_COLUMN["AllowsTearing"]]),
                float(row[_COLUMN["msBetweenPresents"]]), int(row[_COLUMN["SyncInterval"]]),
                int(row[_COLUMN["PresentFlags"]]), row[c_chain], row[_COLUMN["Application"]],
            )
        except ValueError:
            health["bad_rows"] += 1
            continue
        pids[record[0]] = pids.get(record[0], 0) + 1
        parsed.append(record)
    if health["short_rows"]:
        problems.append("%d row(s) do not have 20 fields and were left out: the file is damaged, "
                        "frame times next to them span a gap" % health["short_rows"])
    if health["bad_rows"]:
        problems.append("%d row(s) hold a value that is not a number and were left out: the file is damaged"
                        % health["bad_rows"])
    health["process_ids"] = {str(pid): count for pid, count in sorted(pids.items())}
    if not parsed:
        problems.append("the capture file has no usable row")
        return out

    if process_id is None:
        process_id = max(sorted(pids), key=lambda pid: pids[pid])
        health["process_id"] = process_id
    mine = [record for record in parsed if record[0] == process_id]
    health["process_rows"] = len(mine)
    if not mine:
        problems.append("the capture file has no row of process %d (it has process ids %s): "
                        "the runner did not present, or this is not its process id"
                        % (process_id, ", ".join(health["process_ids"]) or "none"))
        return out
    health["applications"] = sorted({record[12] for record in mine})

    chains = {}
    label = {}
    for record in mine:
        if record[1] == 0:
            health["rows_without_swap_chain"] += 1
            continue
        chains[record[1]] = chains.get(record[1], 0) + 1
        label.setdefault(record[1], record[11])
    health["swap_chains"] = len(chains)
    out["swap_chains"] = {label[address]: count for address, count in sorted(chains.items())}
    if not chains:
        problems.append("no row of process %d names a swap chain" % process_id)
        return out
    chosen = max(sorted(chains), key=lambda address: chains[address])
    out["chosen_swap_chain"] = label[chosen]
    health["rows_other_swap_chains"] = sum(count for address, count in chains.items() if address != chosen)

    for record in mine:
        if record[1] == chosen:
            out["qpc"].append(record[2])
            out["ms_in_present"].append(record[3])
            out["ms_gpu_active"].append(record[4])
            out["dropped"].append(record[5])
            out["present_mode"].append(record[6])
            out["allows_tearing"].append(record[7])
            out["ms_between_presents"].append(record[8])
            out["sync_interval"].append(record[9])
            out["present_flags"].append(record[10])
        elif record[1] != 0:
            out["other_swap_chain_qpc"].append(record[2])
    out["other_swap_chain_qpc"].sort()

    if needed_from is not None:
        stamps = out["qpc"]
        last = max((index for index in range(1, len(stamps)) if stamps[index] <= stamps[index - 1]), default=0)
        latest = max(stamps[:last + 1], default=0)
        # Begin with the first row later than every one of them: the frame time of an earlier one may count from a row
        # that stands in the wrong place.
        begin = next((index for index in range(last + 1, len(stamps)) if stamps[index] > latest), None)
        if last and begin is not None and stamps[begin] < needed_from:
            health["rows_left_out_before_flights"] = begin
            for key in _ROW_LISTS:
                del out[key][:begin]
    qpc = out["qpc"]
    between = out["ms_between_presents"]
    health["rows"] = len(qpc)
    health["first_qpc"] = qpc[0]
    health["last_qpc"] = qpc[-1]
    for index in range(1, len(qpc)):
        delta = qpc[index] - qpc[index - 1]
        if delta <= 0:
            health["qpc_not_increasing_rows"] += 1
            if health["qpc_first_not_increasing_row"] is None:
                health["qpc_first_not_increasing_row"] = index + 1
            continue
        deviation = abs(between[index] - delta * 1000.0 / qpc_hz)
        if deviation > health["ms_between_presents_worst_ms"]:
            health["ms_between_presents_worst_ms"] = deviation
        if deviation > CONSISTENCY_TOLERANCE_MS:
            health["ms_between_presents_bad_rows"] += 1
    if health["qpc_not_increasing_rows"]:
        health["qpc_monotonic"] = False
        problems.append("QPCTime is not strictly increasing (%d row(s), the first is row %d of the swap chain): "
                        "the rows are out of order, no frame time is taken from this file"
                        % (health["qpc_not_increasing_rows"], health["qpc_first_not_increasing_row"]))
    if health["ms_between_presents_bad_rows"]:
        health["ms_between_presents_consistent"] = False
        problems.append("msBetweenPresents disagrees with the QPCTime difference to the previous row in %d row(s) "
                        "(worst %.4f ms): presents are missing from the file, or the counter frequency %d is wrong"
                        % (health["ms_between_presents_bad_rows"], health["ms_between_presents_worst_ms"], qpc_hz))
    health["usable"] = health["qpc_monotonic"]
    return out
