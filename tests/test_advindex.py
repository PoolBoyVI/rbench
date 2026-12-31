# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""rbench.advindex: the list of runs behind the Advanced tab's table, its query and the change against a base.

The runs are small ones of tests/fixtures/advanced/make_runs.py (two zones of 6 s and a warm lap), made once for a
class; a test that changes a run works on copies of its own. Where many runs are needed they are entries made in
memory from two real ones. Nothing here is timed: what must stay cheap is counted (how often a run folder is read,
how often two sets of conditions are compared), and the index's clock is one the test sets.
"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.dont_write_bytecode = True

import importlib.util
import json
import re
import shutil
import threading
import unittest
from unittest import mock

import core_support
from rbench import advcache, advindex, analyse, logcheck, report, runners
from test_analyse import build_run

TESTS = os.path.dirname(os.path.abspath(__file__))
EXAMPLES = os.path.join(TESTS, "fixtures", "advanced", "examples")
SERIES_RUN = os.path.join(TESTS, "fixtures", "series", "20261107T090000Z-alder-a")
# The runs of the class's set. A: alder v1.0.0, B: alder v1.1.0, S: spruce.
A1 = "20261203T100000Z-alder-a"      # valid with warnings; made before the memory readings were kept
B1 = "20261203T101000Z-alder-a"      # faster; shaders are built in zone 2 of the measured lap: invalid
A2 = "20261203T102000Z-alder-a"      # a second flight of v1.0.0
B2 = "20261203T103000Z-alder-a"      # a clean flight of v1.1.0
B3 = "20261203T104000Z-alder-b"      # v1.1.0 with another preset: Compare would not rank it with the others
S1 = "20261203T105000Z-spruce-a"     # another runner, slower
ALL = (A1, B1, A2, B2, B3, S1)
NEWEST_FIRST = (S1, B3, B2, A2, B1, A1)
PRESET_DIFFERS = "Compare would not rank these two together. They differ in: preset."
INVALID = "This run is invalid: Compare would leave it out."
NOTHING = "There is nothing to set this row against."


def load_maker():
    """tests/fixtures/advanced/make_runs.py as a module (the maker of the constructed runs)."""
    if "rbench_advanced_runs" in sys.modules:
        return sys.modules["rbench_advanced_runs"]
    spec = importlib.util.spec_from_file_location(
        "rbench_advanced_runs", os.path.join(TESTS, "fixtures", "advanced", "make_runs.py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules["rbench_advanced_runs"] = module
    spec.loader.exec_module(module)
    return module


def load_json(path):
    with open(path, "rb") as handle:
        return json.loads(handle.read().decode("utf-8-sig"))


def edit_json(path, change):
    """Rewrite a JSON file with a change and move its time on: two writes inside one tick of the file system's
    clock can leave the same time, and a change of the same length the same size."""
    data = load_json(path)
    change(data)
    before = os.stat(path).st_mtime_ns
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(data, handle, indent=1)
        handle.write("\n")
    os.utime(path, ns=(before + 2_000_000_000, before + 2_000_000_000))


def index_lines(path):
    """The lines of index.jsonl after its head, as objects."""
    with open(path, "rb") as handle:
        data = handle.read()
    assert b"\r" not in data
    rows = [json.loads(row) for row in data.split(b"\n") if row.strip()]
    assert rows[0] == {"schema": "rbench-advanced-index-1", "entry": advindex.ENTRY}, rows[0]
    return rows[1:]


def percent(value, base):
    return round(100.0 * (value - base) / base, 2)


def variant(entry, run_id, created=None, zone_cells=None, **cells):
    """An entry made in memory: a copy of a real one under another id, with other cells."""
    copy = json.loads(json.dumps(entry))
    copy["id"] = run_id
    copy["run"].update(cells)
    if created is not None:
        copy["run"]["created_utc"] = created
    for zone in copy["zones"]:
        zone.update(zone_cells or {})
    return copy


class Runs(unittest.TestCase):
    """Six small runs, made once for the class. A test that changes a run copies what it needs with copy()."""

    @classmethod
    def setUpClass(cls):
        cls.maker = maker = load_maker()
        cls.root = core_support.temp_dir()
        cls.addClassCleanup(core_support.remove_dir, cls.root)
        cls.made = os.path.join(cls.root, "made")
        assert maker.write_small(cls.made) == [A1, B1]
        (_id, _build, old, options), _new = maker.small_specs()
        clock_frames = maker.clock_frames((1, 2), True, 88.0, maker.SMALL_ZONES)
        maker.write_run(cls.made, A2, "alder", old, **dict(options, repeat=2, seed=73))
        maker.write_run(cls.made, B2, "alder-new", {"base_ms": 15.35, "jitter": 0.06, "marks": clock_frames,
                                                    "memory": maker.MEMORY["alder-new"]},
                        **dict(options, repeat=2, seed=74))
        maker.write_run(cls.made, B3, "alder-new", {"base_ms": 12.0, "jitter": 0.06, "marks": clock_frames,
                                                    "memory": maker.MEMORY["alder-new"]},
                        **dict(options, repeat=1, seed=75, preset="b"))
        maker.write_run(cls.made, S1, "spruce", {"base_ms": 25.0, "jitter": 0.1, "marks": clock_frames,
                                                 "memory": maker.MEMORY["spruce"]},
                        **dict(options, repeat=1, seed=76))

    @classmethod
    def all_read(cls):
        """An index of the six runs with their frames read, made once for the class: for tests that only ask."""
        if "_all_read" not in cls.__dict__:
            cache = os.path.join(cls.root, "cache-all")
            index = advindex.Index(cls.made, cache)
            index.refresh()
            for run_id in ALL:
                found = advcache.frames_from(os.path.join(cls.made, run_id))
                advcache.write_file(advcache.path_of(cache, run_id), found.header, found.qpc, found.never)
                index.note_frames(run_id, found.header)
            cls._all_read = index
        return cls._all_read

    def setUp(self):
        self.addCleanup(advindex.forget)
        self.at = [1000.0]                  # the index's clock, set by the test
        type(self).folders = getattr(type(self), "folders", 0) + 1
        self.work = os.path.join(self.root, "t%d" % self.folders)
        self.runs = os.path.join(self.work, "runs")
        self.cache = os.path.join(self.work, "cache")
        self.addCleanup(core_support.remove_dir, self.work)

    def copy(self, *ids):
        """Copies of the named runs in this test's own runs folder."""
        for run_id in ids:
            shutil.copytree(os.path.join(self.made, run_id), os.path.join(self.runs, run_id))
        return self.runs

    def index(self, runs=None):
        return advindex.Index(runs or self.runs, self.cache, now=lambda: self.at[0])

    def whole(self, *ids):
        """An index of copies of the named runs, every entry made."""
        self.copy(*ids)
        index = self.index()
        index.refresh()
        return index

    def keep_frames(self, run_id, runs=None):
        """Read the run's frames and write its cache file, as a first reading does; the file's head."""
        found = advcache.frames_from(os.path.join(runs or self.runs, run_id))
        advcache.write_file(advcache.path_of(self.cache, run_id), found.header, found.qpc, found.never)
        return found.header

    def file(self):
        return index_lines(os.path.join(self.cache, "index.jsonl"))

    def counted(self):
        """advindex.entry_of with its calls counted: how often a run folder is read."""
        patcher = mock.patch.object(advindex, "entry_of", wraps=advindex.entry_of)
        made = patcher.start()
        self.addCleanup(patcher.stop)
        return made

    def live_lock(self, run_id):
        """LIVE-RUN.lock of the data folder this test's cache lies in, held by this process and naming a run: that
        run is being flown. Without it a record that says "running" is of a run that did not end."""
        path = advcache.lock_of(self.cache)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump({"pid": os.getpid(), "run_id": run_id}, handle)
        self.addCleanup(lambda: os.path.exists(path) and os.remove(path))

    def held(self, entries):
        """An index that holds entries made in memory."""
        index = self.index(os.path.join(self.work, "no-runs"))
        index.entries = {entry["id"]: entry for entry in entries}
        index.order = sorted(index.entries, reverse=True,
                             key=lambda name: (index.entries[name]["run"]["created_utc"], name))
        return index


class Entry(Runs):
    """One run's entry: what it holds, and where each cell comes from."""

    def test_an_entry_from_the_three_files(self):
        run_dir, _info = build_run(self.work, warm=True)
        analyse.analyse_run(run_dir)
        with open(os.path.join(run_dir, "checks.json"), "w", encoding="utf-8", newline="\n") as handle:
            json.dump({"schema": "rbench-checks-1", "run": os.path.basename(run_dir), "verdict": "valid_with_warnings",
                       "checks": [{"id": "conditions.output_size", "scope": "run", "status": "pass"},
                                  {"id": "clean.hitches", "scope": "pass:3", "status": "warn"},
                                  {"id": "camera.track", "scope": "pass:4", "status": "unknown"},
                                  {"id": "camera.timing", "scope": "pass:4", "status": "pass"}]}, handle)
        run, results = load_json(os.path.join(run_dir, "run.json")), load_json(os.path.join(run_dir, "results.json"))
        entry = advindex.entry_of(run_dir)
        self.assertEqual((entry["id"], entry["problem"], entry["frames"]), (os.path.basename(run_dir), None, None))
        self.assertEqual((entry["has_frames"], entry["log_read"], advindex.frames_state(entry)),
                         (True, True, "not_read"))
        # What the entry was made from: the folder's own listing, a pair of size and time for each file that is there.
        self.assertEqual(sorted(entry["from"]), sorted(advindex.SOURCES))
        self.assertEqual(entry["from"], advindex.source_stats(run_dir))
        self.assertEqual(sorted(name for name, found in entry["from"].items() if found is None),
                         ["memory.jsonl", "runner.log"])
        self.assertEqual(entry["from"]["run.json"][0], os.path.getsize(os.path.join(run_dir, "run.json")))
        key = advcache.made_from(run_dir, run)
        self.assertEqual((entry["frame_from"], entry["plan"]),
                         ({"frames": key["frames"], "events": key["events"]}, key["plan"]))
        summary = report.run_summary(run_dir)
        cells, overall = entry["run"], results["overall"]
        for cell, name in (("created_utc", "created_utc"), ("runner", "runner"), ("runner_name", "runner_name"),
                           ("build", "build"), ("build_label", "build_label"), ("preset", "preset"),
                           ("verdict", "verdict"), ("status", "status"), ("mode", "mode"), ("zones", "zones"),
                           ("warm_lap", "warm_lap"), ("fps", "fps_mean_of_zones"), ("fails", "fails")):
            self.assertEqual(cells[cell], summary[name], cell)
        self.assertEqual(cells["fps"], report.shown_mean(results))
        self.assertEqual((cells["verdict"], cells["mode"], cells["start"], cells["practice"]),
                         ("valid_with_warnings", "route", "save", False))
        self.assertEqual((cells["checks_passed"], cells["checks_warned"], cells["checks_failed"],
                          cells["checks_unknown"]), (2, 1, 0, 1))
        for cell, name in (("fps_pooled", "fps_mean"), ("p50_ms", "frametime_p50_ms"), ("seconds", "window_s"),
                           ("frames", "samples"), ("low_1pct_fps", "low_1pct_fps"), ("p99_ms", "frametime_p99_ms"),
                           ("worst_ms", "worst_frame_ms")):
            self.assertEqual(cells[cell], overall[name], cell)
        hz, timeline = run["qpc_hz"], run["timeline_qpc"]
        self.assertEqual(cells["start_world_s"],
                         round((timeline["first_event"] - timeline["runner_started"]) / hz, 3))
        self.assertEqual(cells["run_s"], round((timeline["runner_exited"] - timeline["runner_started"]) / hz, 3))
        self.assertEqual(cells["start_first_flight_s"], round(
            (results["warm_lap_zones"][0]["window_qpc"][0] - timeline["runner_started"]) / hz, 3))
        self.assertEqual((cells["capture_backend"], cells["events_lost"]), (run["capture"].get("backend"), 0))
        self.assertEqual((cells["live_frames_read"], cells["live_asked"]), (None, None))
        self.assertEqual(entry["cond"], [report.comparability_key(run, results, load_json(
            os.path.join(run_dir, "checks.json")), run_dir).get(field) for field in report.KEY_FIELDS])
        self.assertEqual([(zone["zone"], zone["pass"], zone["zone_name"]) for zone in entry["zones"]],
                         [(1, 3, "island-road"), (2, 4, "downtown")])
        for zone, measured in zip(entry["zones"], results["zones"]):
            for cell, name in (("fps", "fps_mean"), ("p50_ms", "frametime_p50_ms"), ("p95_ms", "frametime_p95_ms"),
                               ("p99_ms", "frametime_p99_ms"), ("p99_9_ms", "frametime_p99_9_ms"),
                               ("frames", "samples"), ("seconds", "window_s"), ("worst_ms", "worst_frame_ms"),
                               ("frames_over_100ms", "frames_over_100ms"), ("low_0_1pct_fps", "low_0_1pct_fps")):
                self.assertEqual(zone[cell], measured[name], cell)
            self.assertEqual(zone["never_shown_pct"], 100.0 * measured["diagnostics"]["dropped_share"])
            self.assertEqual(zone["present_modes"], measured["diagnostics"]["present_modes"])
            self.assertEqual((zone["stutters"], zone["spark_ms"], zone["few_frames"], zone["capped"]),
                             (None, None, False, False))
        # The worse of a zone's checks, and of a run the worst of its zones.
        self.assertEqual([(zone["clean"], zone["camera"], zone["camera_track"], zone["camera_timing"])
                          for zone in entry["zones"]],
                         [("warn", None, None, None), (None, "unknown", "unknown", "pass")])
        self.assertEqual((cells["clean"], cells["camera"]), ("warn", "unknown"))
        json.dumps(entry)

    def test_every_column_has_its_cell(self):
        entry = advindex.entry_of(os.path.join(self.made, B1))
        for column in advindex.COLUMNS:
            name = column["id"]
            if name in advindex.CHANGE_COLUMNS or name.startswith("cond_"):
                continue
            with self.subTest(column=name):
                if column["level"] in ("run", "both") and name != "spark_ms":
                    self.assertIn(name, entry["run"])
                if column["level"] in ("zone", "both"):
                    self.assertIn(name, entry["zones"][0])
        self.assertEqual(len(entry["cond"]), sum(1 for column in advindex.COLUMNS if column["id"].startswith("cond_")))

    def test_the_shader_figures_of_a_pass(self):
        run_dir = os.path.join(self.made, B1)
        entry = advindex.entry_of(run_dir)
        # What the run was constructed with: shaders being built in two reports of zone 2, 14 at once; the two long
        # frames that waited for them and the frame of the clock change, each a hitch line; one stall.
        first, second = entry["zones"]
        self.assertEqual([(zone["game_reports"], zone["shader_reports"], zone["shader_most"], zone["hitch_lines"],
                           zone["hitch_longest_ms"], zone["stall_lines"]) for zone in (first, second)],
                         [(6, 0, 0, 1, 88.0, 0), (6, 2, 14, 3, 140.0, 1)])
        self.assertEqual([entry["run"][name] for name in advindex.LOG_COLUMNS], [12, 2, 14, 4, 140.0, 1])
        # The same a second way: counted as the checks count.
        run, results = load_json(os.path.join(run_dir, "run.json")), load_json(os.path.join(run_dir, "results.json"))
        found = logcheck.reports(logcheck.read_log(os.path.join(run_dir, "runner.log")))
        for zone, measured in zip(entry["zones"], results["zones"]):
            start, end = measured["window_qpc"]
            figures = logcheck.pass_figures(found, logcheck.Clock(run), {"start_qpc": start, "end_qpc": end})
            self.assertEqual((zone["game_reports"], zone["shader_reports"], zone["hitch_lines"], zone["stall_lines"]),
                             (figures["reports"], figures["shader_reports"], figures["hitch_lines"],
                              figures["stall_lines"]))
        # Without a log, and with a log that cannot be placed on the flight's clock, nobody knows.
        self.copy(B1, B2)
        os.remove(os.path.join(self.runs, B1, "runner.log"))
        edit_json(os.path.join(self.runs, B2, "run.json"), lambda record: record.pop("clock_sync"))
        for run_id in (B1, B2):
            entry = advindex.entry_of(os.path.join(self.runs, run_id))
            self.assertEqual((entry["problem"], entry["log_read"]), (None, True))
            for cells in [entry["run"]] + entry["zones"]:
                self.assertEqual([cells[name] for name in advindex.LOG_COLUMNS], [None] * 6, run_id)

    def test_the_memory_readings_of_a_zone(self):
        new, old = (advindex.entry_of(os.path.join(self.made, run_id)) for run_id in (B1, A1))
        with open(os.path.join(self.made, B1, "memory.jsonl"), encoding="utf-8") as handle:
            looks = [json.loads(line) for line in handle][1:]
        self.assertEqual(new["run"]["memory_looks"], len(looks))
        results = load_json(os.path.join(self.made, B1, "results.json"))
        for zone, measured in zip(new["zones"], results["zones"]):
            start, end = measured["window_qpc"]
            inside = [row for row in looks if start <= row[0] <= end]
            self.assertEqual((zone["memory_looks"], zone["vram_mb"], zone["card_used_mb"], zone["ram_mb"]),
                             (len(inside), max(row[1] for row in inside), max(row[2] for row in inside),
                              max(row[3] for row in inside)))
        # A run made before the readings were kept has the highest values of the whole run only.
        self.assertEqual((old["run"]["memory_looks"], old["run"]["vram_mb"], old["run"]["card_share_pct"]),
                         (None, 7350.0, 68.5))
        self.assertEqual([(zone["memory_looks"], zone["vram_mb"]) for zone in old["zones"]], [(None, None)] * 2)

    def test_what_the_live_view_cost_a_run(self):
        self.copy(A1, A2, B2)
        edit_json(os.path.join(self.runs, A2, "run.json"),
                  lambda record: record.update(live={"asked": 31, "frames": None}))
        edit_json(os.path.join(self.runs, B2, "run.json"), lambda record: record.update(
            live={"asked": 40, "frames": {"looks": 19, "bytes": 400000}}, fake={"speed": 4.0}))
        said = {run_id: advindex.entry_of(os.path.join(self.runs, run_id))["run"] for run_id in (A1, A2, B2)}
        self.assertEqual([(said[run_id]["live_frames_read"], said[run_id]["live_asked"], said[run_id]["practice"])
                          for run_id in (A1, A2, B2)], [(None, None, False), (False, 31, False), (True, 40, True)])

    def test_a_runs_frames_never_shown_count_every_present_once(self):
        """A run's share of frames that never reached the screen is that of all its presents together: a zone of
        300 presents weighs three times as much as one of 100. The plain mean of the zones' shares would be 30 %."""
        self.copy(A2)

        def two_zones(results):
            for zone, presents, share in zip(results["zones"], (100, 300), (0.5, 0.1)):
                zone["presents"] = presents
                zone["diagnostics"]["dropped_share"] = share
        edit_json(os.path.join(self.runs, A2, "results.json"), two_zones)
        entry = advindex.entry_of(os.path.join(self.runs, A2))
        self.assertEqual([zone["never_shown_pct"] for zone in entry["zones"]], [50.0, 10.0])
        self.assertAlmostEqual(entry["run"]["never_shown_pct"], 20.0, places=9)

    def test_a_folder_that_cannot_be_read_is_a_row_with_a_problem(self):
        self.copy(A1, B1)
        with open(os.path.join(self.runs, A1, "run.json"), "w", encoding="utf-8") as handle:
            handle.write("[1, 2")
        real = report.summary_of

        def summary_of(item):
            if os.path.basename(item["dir"]) == B1:
                raise ValueError("a record of a shape nobody expected")
            return real(item)
        with mock.patch.object(report, "summary_of", summary_of):
            index = self.index()
            index.refresh()
        odd, damaged = index.entries[B1], index.entries[A1]
        self.assertEqual((odd["problem"], odd["run"]["verdict"], odd["run"]["status"], odd["zones"],
                          advindex.frames_state(odd)),
                         ("ValueError: a record of a shape nobody expected", "invalid", None, [], "none"))
        self.assertEqual([name for name, value in odd["run"].items() if value is not None], ["verdict"])
        # A run.json that cannot be read is no error: the run is invalid and says nothing of itself.
        self.assertEqual((damaged["problem"], damaged["run"]["verdict"], damaged["run"]["runner"]),
                         (None, "invalid", None))
        rows = advindex.query(index, {"rows": "runs", "base": {"kind": "build_before"}})["data"]
        self.assertEqual([(row["run"], row["problem"], row["verdict"]) for row in rows],
                         [(B1, "ValueError: a record of a shape nobody expected", "invalid"), (A1, None, "invalid")])
        self.assertEqual(advindex.query(index, {"rows": "zones", "runs": [B1]})["data"], [])
        json.dumps(self.file())

    def test_a_problem_names_no_folder_of_the_user(self):
        """An error's own text can hold the run's whole path (a system error names the file), and people share
        pictures of the page: the row's sentence is written by the rule of the marks."""
        self.copy(A1, B1)
        errors = {A1: PermissionError(13, "Permission denied", os.path.join(self.runs, A1, "results.json")),
                  B1: ValueError("no figures in %s, nor in D:\\Games\\elsewhere\\results.json"
                                 % os.path.join(self.runs, B1))}

        def load_run(run_dir):
            raise errors[os.path.basename(run_dir)]
        with mock.patch.object(report, "load_run", load_run):
            index = self.index()
            index.refresh()
        # (Told by a folder's own name: an error's text writes a Windows path with doubled back-slashes.)
        self.assertIn(os.path.basename(self.root), str(errors[A1]), "the error itself names the folder")
        self.assertEqual(index.entries[A1]["problem"], "PermissionError: Permission denied")
        self.assertEqual(index.entries[B1]["problem"],
                         "ValueError: no figures in <run>, nor in <path>\\results.json")
        rows = advindex.query(index, {"rows": "runs"})["data"]
        self.assertEqual([row["problem"] for row in rows], [index.entries[B1]["problem"], index.entries[A1]["problem"]])
        self.assertNotIn(os.path.basename(self.root), json.dumps(rows))

    def test_one_odd_folder_does_not_take_the_table_down(self):
        """A run folder from elsewhere, or a damaged file, can hold a list or an object where rbench writes a text,
        or a number that is none (Python's reader takes 1e999 and NaN). The run stays a row, the other runs stay
        rows, and its conditions differ from those of a run with the plain value."""
        self.copy(A1, B1, A2)
        edit_json(os.path.join(self.runs, B1, "run.json"), lambda record: (
            record["machine"].update(display=["3840x2160@60"], driver={"version": 1}),
            record.update(tool_version=["2"]), record["memory"].update(vram_peak_mb=float("inf"))))
        edit_json(os.path.join(self.runs, A2, "results.json"), lambda results: (
            results.update(fps_mean_of_zones=float("inf"), frame_source=["PresentMon"])))
        index = self.index()
        state = index.refresh()
        self.assertEqual((state["runs"], state["read"], state["problem"]), (3, 3, None))
        self.assertEqual([entry["problem"] for entry in index.entries.values()], [None] * 3)
        for entry in index.entries.values():
            hash(entry["cond"])             # the table's query keeps what two sets of conditions say of each other
            for value in entry["cond"]:
                self.assertTrue(value is None or isinstance(value, (str, bool, int, float)), value)
        odd = dict(zip(report.KEY_FIELDS, index.entries[B1]["cond"]))
        plain = dict(zip(report.KEY_FIELDS, index.entries[A1]["cond"]))
        self.assertEqual((odd["display"], plain["display"]), ('["3840x2160@60"]', "3840x2160@60"))
        self.assertEqual(odd["graphics driver"], '{"version": 1}')
        # No figure is an infinity: the cell is empty.
        self.assertEqual((index.entries[B1]["run"]["vram_mb"], index.entries[A2]["run"]["fps"]), (None, None))
        for request in ({"rows": "runs"}, {"rows": "zones", "base": {"kind": "build_before"}},
                        {"rows": "runs", "base": {"kind": "run", "id": A1}}, {"rows": "runs", "runs": [A1]}):
            answer = advindex.query(index, request)
            json.dumps(answer, allow_nan=False)
        rows = {row["run"]: row["change"] for row in advindex.query(index, {"base": {"kind": "run", "id": A1}})["data"]}
        self.assertEqual(rows[B1]["why"][0], "Compare would not rank these two together. They differ in: graphics "
                                             "driver and display.")
        json.dumps(advindex.run_view(index, B1, os.path.join(self.runs, B1), None), allow_nan=False)
        # A kept line that holds such a value (written by an earlier version) is a damaged line: that run is read
        # again, and the list says so once.
        path = os.path.join(self.cache, "index.jsonl")
        with open(path, "rb") as handle:
            lines = handle.read().split(b"\n")
        kept = json.loads(lines[1])
        kept["cond"][0] = ["a", "list"]
        with open(path, "wb") as handle:
            handle.write(b"\n".join([lines[0], json.dumps(kept).encode("ascii")] + lines[2:]))
        made = self.counted()
        again = self.index()
        state = again.refresh()
        self.assertEqual((made.call_count, state["read"]), (1, 3))
        self.assertEqual(state["problem"], "1 line of the list of runs kept by rbench was damaged. That run is read "
                                           "again.")
        self.assertEqual(advindex.query(again, {"rows": "runs"})["total"], 3)


class Frames(Runs):
    """The figures that need every frame: they come from the head of a run's frame cache."""

    def test_the_frame_figures_come_with_the_cache(self):
        index = self.whole(A1, B1)
        self.assertEqual((index.state()["frames_read"], index.state()["frames_to_read"]), (0, 2))
        header = self.keep_frames(B1)
        index.note_frames(B1, header)
        entry = index.entries[B1]
        passes = {one["pass"]: one for one in header["passes"]}
        for zone in entry["zones"]:
            one = passes[zone["pass"]]
            self.assertEqual([zone[name] for name in advindex.FRAME_COLUMNS + ("spark_ms",)],
                             [one[name] for name in advindex.FRAME_COLUMNS + ("spark_ms",)])
            self.assertEqual(len(zone["spark_ms"]), advcache.SPARK_POINTS)
        # A run: the sums over its measured zones, the longest of their stutters, the plain mean of their unevenness.
        measured = [passes[3], passes[4]]
        self.assertEqual([one["stutters"] for one in measured], [1, 3])
        self.assertEqual((entry["run"]["stutters"], entry["run"]["stutter_lost_ms"], entry["run"]["stutter_longest_ms"],
                          entry["run"]["unevenness_pct"]),
                         (4, sum(one["stutter_lost_ms"] for one in measured), 175.0,
                          sum(one["unevenness_pct"] for one in measured) / 2))
        self.assertEqual((advindex.frames_state(entry), advindex.frames_state(index.entries[A1])),
                         ("ready", "not_read"))
        self.assertEqual((index.state()["frames_read"], index.state()["frames_to_read"]), (1, 1))
        rows = advindex.query(index, {"rows": "runs", "columns": ["stutters", "spark_ms"], "runs": [B1]})["data"]
        self.assertEqual(rows[0]["cells"], [4, passes[3]["spark_ms"] + passes[4]["spark_ms"]])
        # A head of other files, and a run the index does not know: nothing happens.
        other = dict(header, made_from=dict(header["made_from"], frames=[1, 2]))
        index.note_frames(A1, other)
        index.note_frames("20991231T000000Z-none-a", header)
        self.assertEqual(advindex.frames_state(index.entries[A1]), "not_read")
        self.assertEqual(sorted(index.entries), [A1, B1])

    def test_they_survive_a_new_label(self):
        index = self.whole(A1, B1)
        index.note_frames(B1, self.keep_frames(B1))
        os.remove(advcache.path_of(self.cache, B1))             # the figures are the entry's now
        made = self.counted()
        report.set_label(os.path.join(self.runs, B1), "after the driver update")
        index.refresh(force=True)
        self.assertEqual(made.call_count, 1, "the run whose run.json changed, and no other")
        entry = index.entries[B1]
        self.assertEqual((entry["run"]["label"], entry["run"]["stutters"], advindex.frames_state(entry)),
                         ("after the driver update", 4, "ready"))

    def test_they_come_back_from_the_cache_files_when_the_index_is_lost(self):
        index = self.whole(A1, B1)
        index.note_frames(B1, self.keep_frames(B1))
        os.remove(os.path.join(self.cache, "index.jsonl"))
        with mock.patch.object(advcache, "frames_from", side_effect=AssertionError("no frame file is read")):
            again = self.index()
            again.refresh()
        self.assertEqual({name: advindex.frames_state(entry) for name, entry in again.entries.items()},
                         {A1: "not_read", B1: "ready"})
        self.assertEqual(again.entries[B1]["run"]["stutters"], 4)
        self.assertEqual(json.loads(json.dumps(again.entries)), json.loads(json.dumps(index.entries)))

    def test_the_frame_key_is_read_one_way(self):
        """A folder's listing and a file asked on its own need not agree on Windows: whether a cache belongs to an
        entry is decided by what both read the same way."""
        self.copy(A1, B1)
        self.keep_frames(B1)
        real = advindex.source_stats

        def listing(run_dir):
            found = real(run_dir)
            size, changed = found["presentmon-frames.csv"]
            found["presentmon-frames.csv"] = [size, changed - 5_000_000_000]
            return found
        with mock.patch.object(advindex, "source_stats", listing):
            index = self.index()
            index.refresh()
            self.assertEqual(advindex.frames_state(index.entries[B1]), "ready")
            index.note_frames(A1, self.keep_frames(A1))
            self.assertEqual(advindex.frames_state(index.entries[A1]), "ready")
            index.refresh(force=True)
        self.assertEqual((index.state()["frames_read"], index.state()["frames_to_read"]), (2, 0))

    def test_frames_kept_after_the_entry_was_made_are_found_at_the_next_look(self):
        """A run's frames are kept last of all, when its other files are written: an entry made a moment before
        does not have them, and no file of the run changes after."""
        index = self.whole(A1, B1)
        made = self.counted()
        self.keep_frames(B1)                            # as the end of a run does it: nobody tells the index
        index.refresh()
        self.assertEqual(advindex.frames_state(index.entries[B1]), "not_read", "no look inside the three seconds")
        index.refresh(force=True)
        entry = index.entries[B1]
        self.assertEqual((made.call_count, advindex.frames_state(entry), entry["run"]["stutters"]), (1, "ready", 4))
        index.refresh(force=True)
        self.assertEqual(made.call_count, 1)
        # A cache file that was made from other files is tried once, and not at every look.
        found = advcache.frames_from(os.path.join(self.runs, A1))
        advcache.write_file(advcache.path_of(self.cache, A1), dict(found.header, made_from=dict(
            found.header["made_from"], events=[1, 2])), found.qpc, found.never)
        for looks in (1, 2, 3):
            index.refresh(force=True)
            self.assertEqual((made.call_count, advindex.frames_state(index.entries[A1])), (2, "not_read"), looks)
        # Another start of the app tries it once more, and then no more.
        again = self.index()
        for looks in (1, 2):
            again.refresh(force=True)
            self.assertEqual(made.call_count, 3, looks)
        self.assertEqual({name: advindex.frames_state(entry) for name, entry in again.entries.items()},
                         {A1: "not_read", B1: "ready"})

    def test_a_frame_note_before_the_first_look(self):
        self.whole(A1, B1)
        header = self.keep_frames(B1)
        again = self.index()
        again.note_frames(B1, header)                   # the kept list is read for it
        self.assertEqual((sorted(again.entries), advindex.frames_state(again.entries[B1])), ([A1, B1], "ready"))
        self.assertEqual(again.state()["frames_read"], 1)
        self.assertEqual([row["id"] for row in self.file()], [B1, A1, B1])

    def test_a_run_without_a_frame_file(self):
        self.copy(A1)
        os.remove(os.path.join(self.runs, A1, "presentmon-frames.csv"))
        index = self.index()
        index.refresh()
        self.assertEqual((advindex.frames_state(index.entries[A1]), index.state()["frames_to_read"]), ("none", 0))


class Staleness(Runs):
    """What is read again, and when."""

    def test_nothing_is_read_twice(self):
        self.copy(A1, B1)
        made = self.counted()
        index = self.index()
        self.assertEqual(index.refresh(), {"runs": 2, "read": 2, "building": False, "frames_read": 0,
                                           "frames_to_read": 2, "problem": None})
        self.assertEqual(made.call_count, 2)
        index.refresh(force=True)
        self.assertEqual(made.call_count, 2, "a second look finds nothing new")
        again = self.index()
        again.refresh(force=True)
        self.assertEqual(made.call_count, 2, "another start of the app reads the kept list, and no run")
        self.assertEqual(json.loads(json.dumps(again.entries)), json.loads(json.dumps(index.entries)))
        self.assertEqual(again.order, [B1, A1])

    def test_a_changed_run_is_read_again(self):
        index = self.whole(A1, B1)
        made = self.counted()
        edit_json(os.path.join(self.runs, A1, "checks.json"), lambda checks: checks["checks"].append(
            {"id": "conditions.output_size", "scope": "run", "status": "fail", "expected": "3840x2160",
             "observed": "2560x1440", "evidence": "constructed"}))
        index.refresh(force=True)
        self.assertEqual(made.call_count, 1)
        self.assertEqual(index.entries[A1]["run"]["checks_failed"], 1)

    def test_a_removed_and_a_new_folder(self):
        index = self.whole(A1, B1)
        index.note_frames(B1, self.keep_frames(B1))
        made = self.counted()
        shutil.rmtree(os.path.join(self.runs, B1))
        self.copy(A2)
        state = index.refresh(force=True)
        self.assertEqual((state["runs"], state["read"], state["frames_read"]), (2, 2, 0))
        self.assertEqual((sorted(index.entries), index.order, made.call_count), ([A1, A2], [A2, A1], 1))
        self.assertFalse(os.path.exists(advcache.path_of(self.cache, B1)), "what was worked out from a run goes too")
        self.assertIn({"id": B1, "gone": True}, self.file())
        again = self.index()
        again.refresh()
        self.assertEqual((sorted(again.entries), made.call_count), ([A1, A2], 1))
        # A folder without a run.json is no run.
        os.makedirs(os.path.join(self.runs, "not-a-run"))
        self.assertEqual(index.refresh(force=True)["runs"], 2)

    def test_a_folder_whose_name_is_no_runs_is_not_listed(self):
        """A copy made in Explorer ("<id> - Copy") has a name no route of the page could open: it is no row with
        figures that cannot be opened and no run whose frames wait to be read; one sentence says why it is missing."""
        index = self.whole(A1)
        self.assertEqual((index.unlisted, advindex.query(index, {"columns": ["fps"]})["notes"]), (0, []))
        for name in (A1 + " - Copy", "20261203T100000Z alder"):
            shutil.copytree(os.path.join(self.made, A1), os.path.join(self.runs, name))
        made = self.counted()
        state = index.refresh(force=True)
        self.assertEqual((state["runs"], state["frames_to_read"], made.call_count, index.unlisted), (1, 1, 0, 2))
        answer = advindex.query(index, {"rows": "runs", "columns": ["fps"]})
        self.assertEqual([row["run"] for row in answer["data"]], [A1])
        self.assertEqual(answer["notes"], [
            "2 folders of the runs folder are not listed: a run folder's name has only letters, digits, '.', '_' "
            "and '-' (a copy made in Explorer gets a blank). Rename such a folder to see it here."])
        for request in ({"rows": "zones", "columns": ["fps"]}, {"runs": []}):
            self.assertEqual(advindex.query(index, request)["notes"], answer["notes"])
        shutil.rmtree(os.path.join(self.runs, "20261203T100000Z alder"))
        index.refresh(force=True)
        note = advindex.query(index, {"columns": ["fps"]})["notes"][0]
        self.assertTrue(note.startswith("1 folder of the runs folder is not listed: a run folder's name has "), note)
        # Renamed, it is a run like every other.
        os.rename(os.path.join(self.runs, A1 + " - Copy"), os.path.join(self.runs, A2))
        self.assertEqual((index.refresh(force=True)["runs"], index.unlisted), (2, 0))
        self.assertEqual(advindex.query(index, {"columns": ["fps"]})["notes"], [])

    def test_a_runs_folder_that_cannot_be_listed_changes_nothing(self):
        """A drive that is away for a moment, a folder without rights: a listing that failed is no proof that the
        runs are gone. No entry is dropped, no kept frame file is removed, and the list says what happened."""
        index = self.whole(A1, B1)
        for run_id in (A1, B1):
            index.note_frames(run_id, self.keep_frames(run_id))
        before = (sorted(index.entries), index.order, sorted(os.listdir(os.path.join(self.cache, "frames"))),
                  len(self.file()))
        self.assertEqual(index.state()["frames_read"], 2)
        real = os.scandir

        def scandir(path):
            if os.path.normcase(os.path.abspath(path)) == os.path.normcase(os.path.abspath(self.runs)):
                raise PermissionError(13, "Access is denied", path)
            return real(path)
        made = self.counted()
        with mock.patch.object(advindex.os, "scandir", scandir):
            state = index.refresh(force=True)
            self.assertEqual(state, {"runs": 2, "read": 2, "building": False, "frames_read": 2, "frames_to_read": 0,
                                     "problem": "The runs folder could not be read just now (Access is denied). The "
                                                "runs listed are those rbench knew before."})
            self.assertEqual(advindex.query(index, {})["total"], 2)
        self.assertEqual((sorted(index.entries), index.order, sorted(os.listdir(os.path.join(self.cache, "frames"))),
                          len(self.file())), before)
        self.assertNotIn(self.root, state["problem"])
        # When the folder can be listed again nothing has to be read again, and the sentence goes.
        state = index.refresh(force=True)
        self.assertEqual((state["problem"], state["frames_read"], made.call_count), (None, 2, 0))
        # A data folder that never had a run says nothing: there is no runs folder yet.
        empty = advindex.Index(os.path.join(self.work, "no-runs-yet"), os.path.join(self.work, "cache-of-none"))
        self.assertEqual(empty.refresh()["problem"], None)

    def test_a_flying_run_is_read_at_every_look(self):
        self.copy(A1, B1)
        edit_json(os.path.join(self.runs, B1, "run.json"), lambda record: record.update(status="running"))
        self.live_lock(B1)
        made = self.counted()
        index = self.index()
        index.refresh()
        self.assertEqual((made.call_count, advindex.frames_state(index.entries[B1])), (2, "live"))
        for looks in (1, 2, 3):
            self.assertEqual(index.refresh(force=True)["building"], False)
            self.assertEqual(made.call_count, 2 + looks)
        self.assertEqual([args[0] for args, _ in made.call_args_list[2:]], [os.path.join(self.runs, B1)] * 3)

    def test_a_flying_run_is_not_written_to_the_file(self):
        self.copy(A1, B1)
        edit_json(os.path.join(self.runs, B1, "run.json"), lambda record: record.update(status="running"))
        self.live_lock(B1)
        index = self.index()
        index.refresh()
        index.refresh(force=True)
        self.assertEqual([row["id"] for row in self.file()], [A1])
        index.compact()
        self.assertEqual([row["id"] for row in self.file()], [A1])
        self.assertEqual(index.order, [B1, A1], "it is in the table all the same")
        # When it has ended it is a run like every other.
        edit_json(os.path.join(self.runs, B1, "run.json"), lambda record: record.update(status="complete"))
        index.refresh(force=True)
        self.assertEqual([row["id"] for row in self.file()], [A1, B1])

    def test_a_run_whose_rbench_was_ended_hard_has_ended(self):
        """Its record still says "running" (rbench was killed, the PC went down) and nothing flies it: no live run
        of the data folder names it. It is a run that did not end: kept like every other, read once, and its
        frames wait to be read, where a run that flies is read at every look and never offered."""
        self.copy(A1, B1)
        edit_json(os.path.join(self.runs, B1, "run.json"), lambda record: record.update(status="running"))
        made = self.counted()
        index = self.index()
        index.refresh()
        entry = index.entries[B1]
        self.assertEqual((entry["run"]["status"], advindex.frames_state(entry)), ("did_not_end", "not_read"))
        self.assertEqual(index.state()["frames_to_read"], 2)
        for _look in (1, 2):
            index.refresh(force=True)
        self.assertEqual(made.call_count, 2, "it is not read again at every look")
        self.assertEqual(sorted(row["id"] for row in self.file()), [A1, B1])
        row = advindex.query(index, {"runs": [B1]})["data"][0]
        self.assertEqual((row["status"], row["frames_state"]), ("did_not_end", "not_read"))
        view = advindex.run_view(index, B1, os.path.join(self.runs, B1), None)
        self.assertEqual((view["status"], view["frames_state"]), ("did_not_end", "not_read"))
        # A live run that names another run does not make it fly; one that names it does (peek asks at once).
        self.live_lock(A1)
        self.assertEqual(advindex.frames_state(self.index().peek(B1, os.path.join(self.runs, B1))), "not_read")
        self.live_lock(B1)
        peeked = self.index().peek(B1, os.path.join(self.runs, B1))
        self.assertEqual((peeked["run"]["status"], advindex.frames_state(peeked)), ("running", "live"))
        # entry_of alone takes the record's word: who asks without a data folder cannot know.
        self.assertEqual(advindex.entry_of(os.path.join(self.runs, B1))["run"]["status"], "running")

    def test_the_look_is_not_repeated_inside_three_seconds(self):
        index = self.whole(A1)
        self.copy(B1)
        for later, runs in ((2.9, 1), (3.1, 2)):
            self.at[0] = 1000.0 + later
            self.assertEqual(index.refresh()["runs"], runs, "%s s after the look" % later)
        # Asked for at once, it is done at once.
        self.copy(A2)
        self.at[0] += 0.1
        self.assertEqual(index.refresh()["runs"], 2)
        self.assertEqual(index.refresh(force=True)["runs"], 3)

    def test_a_budget_leaves_the_rest_for_the_next_call(self):
        self.copy(A1, B1, A2)
        made = self.counted()
        index = self.index()
        seen = []
        for call in (1, 2, 3):
            state = index.refresh(budget_s=0)
            seen.append((state["runs"], state["read"], state["building"], len(index.pending), made.call_count))
        self.assertEqual(seen, [(3, 1, True, 2, 1), (3, 2, True, 1, 2), (3, 3, False, 0, 3)])
        self.assertEqual(index.order, [A2, B1, A1])
        self.assertEqual(len(self.file()), 3)

    def test_the_newest_run_is_made_first(self):
        self.copy(A1, B1, A2)
        index = self.index()
        index.refresh(budget_s=0)
        self.assertEqual((list(index.entries), index.pending), ([A2], [B1, A1]))

    def test_without_make_no_entry_is_made(self):
        """What the routes of one run ask for: the folder is looked at, the runs that wait are known, none is read."""
        self.copy(A1, B1)
        made = self.counted()
        index = self.index()
        state = index.refresh(make=False)
        self.assertEqual((state["runs"], state["read"], state["building"], made.call_count), (2, 0, True, 0))
        self.assertEqual((index.pending, index.entries), ([B1, A1], {}))
        self.assertEqual(index.refresh(force=True, make=False)["read"], 0)
        self.assertEqual(index.refresh()["read"], 2)

    def test_a_request_that_makes_no_entry_does_not_wait_for_one_that_does(self):
        """The routes of one run never wait for the list of runs: while a table request reads run folders, a request
        that may make no entry answers from what is there. No time is measured: the reading is held until the other
        request has answered."""
        self.copy(A1, B1, A2)
        index = self.index()
        reading, go_on = threading.Event(), threading.Event()
        real = advindex.entry_of

        def held(run_dir, read_log=True, **more):
            reading.set()
            go_on.wait(60)
            return real(run_dir, read_log=read_log, **more)
        answers = {}

        def ask():
            answers["state"] = index.refresh(force=True, make=False)
            answers["rows"] = advindex.query(index, {"rows": "runs"})["total"]
        with mock.patch.object(advindex, "entry_of", held):
            table = threading.Thread(target=index.refresh, daemon=True)
            table.start()
            self.assertTrue(reading.wait(60), "the table request began to read")
            other = threading.Thread(target=ask, daemon=True)
            other.start()
            other.join(60)
            waited = other.is_alive()
            go_on.set()
            table.join(60)
            other.join(60)
        self.assertFalse(waited, "it answered while the first run folder was still being read")
        self.assertEqual(answers, {"rows": 0, "state": {"runs": 3, "read": 0, "building": True, "frames_read": 0,
                                                        "frames_to_read": 0, "problem": None}})
        self.assertEqual((index.state()["read"], index.state()["building"]), (3, False))

    def test_peek_makes_one_entry_and_stores_none(self):
        self.copy(A1, B1)
        self.keep_frames(B1)
        made = self.counted()
        index = self.index()
        index.refresh(make=False)
        entry = index.peek(B1, os.path.join(self.runs, B1))
        self.assertEqual((made.call_count, index.entries, len(index.pending)), (1, {}, 2))
        self.assertEqual((entry["id"], entry["run"]["stutters"], advindex.frames_state(entry)), (B1, 4, "ready"))
        index.refresh()
        self.assertEqual(made.call_count, 3)
        self.assertIs(index.peek(B1, os.path.join(self.runs, B1)), index.entries[B1])
        self.assertEqual(made.call_count, 3, "an entry that is there is not made again")
        # One that waits to be made again is not taken from the list.
        edit_json(os.path.join(self.runs, B1, "run.json"), lambda record: record.update(label="changed"))
        index.refresh(force=True, make=False)
        self.assertEqual(index.peek(B1, os.path.join(self.runs, B1))["run"]["label"], "changed")
        self.assertEqual((made.call_count, index.entries[B1]["run"]["label"]), (4, "constructed"))

    def test_a_large_log_waits_for_a_quiet_moment(self):
        self.copy(A1, B1)
        made = self.counted()
        index = self.index()
        with mock.patch.object(logcheck, "QUIET_LOG_BYTES", 1000), \
                mock.patch.object(logcheck, "read_log", wraps=logcheck.read_log) as read:
            index.refresh(read_logs=False)
            self.assertEqual((read.call_count, made.call_count), (0, 2))
            for entry in index.entries.values():
                self.assertFalse(entry["log_read"])
                for cells in [entry["run"]] + entry["zones"]:
                    self.assertEqual([cells[name] for name in advindex.LOG_COLUMNS], [None] * 6)
            self.assertEqual(index.entries[B1]["run"]["fps"],
                             report.shown_mean(load_json(os.path.join(self.runs, B1, "results.json"))))
            answer = advindex.query(index, {"rows": "runs", "columns": ["shader_reports"]})
            self.assertEqual(answer["notes"],
                             ["rbench reads the game's log of some of these runs when no benchmark or game runs any "
                              "more."])
            self.assertEqual(advindex.query(index, {"rows": "runs", "columns": ["fps"]})["notes"], [])
            calls = made.call_count
            # A request that may make no entry, and one beside the benchmark, leave them as they are.
            self.assertEqual(index.refresh(make=False)["building"], False)
            self.assertEqual(index.refresh(read_logs=False)["building"], False)
            self.assertEqual(made.call_count, calls)
            # The first request of a quiet moment reads the logs: no look at the folder is needed for it.
            state = index.refresh()
            self.assertEqual((state["building"], made.call_count - calls, read.call_count), (False, 2, 2))
            self.assertEqual([index.entries[name]["run"]["shader_reports"] for name in (A1, B1)], [0, 2])
            self.assertEqual(index.refresh()["read"], 2)
            self.assertEqual(made.call_count - calls, 2)
        # A log under the limit is read beside a benchmark too.
        again = advindex.Index(self.runs, os.path.join(self.work, "cache-2"), now=lambda: self.at[0])
        again.refresh(read_logs=False)
        self.assertEqual([(again.entries[name]["log_read"], again.entries[name]["run"]["shader_reports"])
                          for name in (A1, B1)], [(True, 0), (True, 2)])


class TheFile(Runs):
    """index.jsonl: one line per change, written anew when it has grown, and what a damaged file costs."""

    def test_one_line_per_change(self):
        index = self.whole(A1, B1)
        self.assertEqual([row["id"] for row in self.file()], [B1, A1])
        report.set_label(os.path.join(self.runs, A1), "a label of another length")
        index.refresh(force=True)
        index.note_frames(B1, self.keep_frames(B1))
        rows = self.file()
        self.assertEqual([row["id"] for row in rows], [B1, A1, A1, B1])
        self.assertEqual((rows[2]["run"]["label"], rows[3]["run"]["stutters"]), ("a label of another length", 4))
        self.assertEqual(rows[3], json.loads(json.dumps(index.entries[B1])))
        self.assertFalse(os.path.exists(os.path.join(self.cache, "index.jsonl.tmp")))

    def test_it_is_written_anew_when_it_has_grown(self):
        index = self.whole(A1, B1)
        header = self.keep_frames(B1)
        for _ in range(60):
            index.note_frames(B1, header)
        self.assertEqual(len(self.file()), 62, "more than two lines for each run and 50")
        report.set_label(os.path.join(self.runs, A1), "one change more")
        index.refresh(force=True)
        rows = self.file()
        self.assertEqual([row["id"] for row in rows], [A1, B1])
        self.assertEqual(rows, [json.loads(json.dumps(index.entries[name])) for name in (A1, B1)])
        again = self.index()
        again.refresh()
        self.assertEqual((again.entries[A1]["run"]["label"], again.entries[B1]["run"]["stutters"]),
                         ("one change more", 4))
        # On demand too.
        index.note_frames(B1, header)
        index.compact()
        self.assertEqual(len(self.file()), 2)

    def test_a_damaged_line_costs_one_run(self):
        self.whole(A1, B1, A2)
        path = os.path.join(self.cache, "index.jsonl")
        with open(path, "rb") as handle:
            rows = handle.read().split(b"\n")
        self.assertEqual(len(rows), 5, "the head, three runs, and the end of the last line")
        for damaged, what in ((rows[:3] + [rows[3][:len(rows[3]) // 2]], "the last line cut off"),
                              (rows[:2] + [b'{"id": "x", "run": 7}'] + rows[3:], "one line that is no entry"),
                              (rows[:2] + [b"\x00\xff not json"] + rows[3:], "one line that cannot be read")):
            with self.subTest(what=what):
                with open(path, "wb") as handle:
                    handle.write(b"\n".join(damaged))
                made = mock.Mock(wraps=advindex.entry_of)
                with mock.patch.object(advindex, "entry_of", made):
                    index = self.index()
                    state = index.refresh()
                self.assertEqual((made.call_count, state["runs"], state["read"]), (1, 3, 3))
                self.assertEqual(state["problem"], "1 line of the list of runs kept by rbench was damaged. That run "
                                                   "is read again.")
                # It is said once: the file was written anew without the line, so the next start finds nothing
                # damaged and reads no run again.
                self.assertEqual(sorted(row["id"] for row in self.file()), sorted([A1, A2, B1]))
                with mock.patch.object(advindex, "entry_of", made):
                    later = self.index()
                    state = later.refresh()
                self.assertEqual((made.call_count, state["read"], state["problem"]), (1, 3, None))
        with open(path, "wb") as handle:
            handle.write(b"\n".join(rows[:1] + [b"not json", b"nor this"] + rows[3:]))
        self.assertEqual(self.index().refresh()["problem"], "2 lines of the list of runs kept by rbench were damaged. "
                                                            "Those runs are read again.")

    def test_a_line_cut_at_the_files_end_is_not_counted_for_ever(self):
        """rbench was ended in the middle of a line: the file ends without a line break. The next line written must
        not be glued to the cut one (the two would be one damaged line at every later start)."""
        self.whole(A1, B1)
        path = os.path.join(self.cache, "index.jsonl")
        with open(path, "rb") as handle:
            whole = handle.read()
        with open(path, "wb") as handle:
            handle.write(whole[:-200])
        problems = []
        for start in (1, 2, 3):
            index = self.index()
            problems.append(index.refresh()["problem"])
            if start == 1:
                self.copy(A2)               # a new run after the cut: its line is appended
                self.at[0] += 10
                index.refresh()
            with open(path, "rb") as handle:
                rows = handle.read().split(b"\n")
            self.assertEqual(rows[-1], b"", "the file ends with a whole line")
            for row in rows[:-1]:
                json.loads(row)
        self.assertEqual(problems, ["1 line of the list of runs kept by rbench was damaged. That run is read again.",
                                    None, None])
        self.assertEqual(sorted(row["id"] for row in self.file()), sorted([A1, A2, B1]))
        # Even when the one line of the one run is cut: the file is written anew, with its head alone.
        with open(path, "wb") as handle:
            handle.write(whole.split(b"\n")[0] + b"\n" + whole.split(b"\n")[1][:50])
        index = self.index(os.path.join(self.work, "no-runs"))
        self.assertIn("1 line of the list", index.refresh()["problem"])
        self.assertEqual(self.file(), [])

    def test_another_file_or_another_version_is_made_again(self):
        self.whole(A1, B1)
        path = os.path.join(self.cache, "index.jsonl")
        with open(path, "rb") as handle:
            good = handle.read()
        made_again = ("The list of runs kept by rbench was damaged or made by another version. It is made again "
                      "from the runs.")
        for content, problem in ((b"not the list of runs\n", made_again),
                                 (good.replace(b'"entry":%d' % advindex.ENTRY, b'"entry":1', 1), made_again),
                                 (good.replace(b"rbench-advanced-index-1", b"rbench-advanced-index-0", 1), made_again),
                                 (b"", None)):
            with self.subTest(content=content[:40]):
                with open(path, "wb") as handle:
                    handle.write(content)
                made = mock.Mock(wraps=advindex.entry_of)
                with mock.patch.object(advindex, "entry_of", made):
                    index = self.index()
                    state = index.refresh()
                self.assertEqual((made.call_count, state["read"], state["problem"]), (2, 2, problem))
                self.assertEqual([row["id"] for row in self.file()], [B1, A1])

    def test_a_list_that_cannot_be_kept_still_answers(self):
        self.copy(A1, B1)
        with open(self.cache, "wb") as handle:        # a file where the cache folder would be: nothing can be kept
            handle.write(b"in the way")
        index = self.index()
        state = index.refresh()
        self.assertEqual((state["runs"], state["read"]), (2, 2))
        self.assertTrue(state["problem"].startswith("The list of runs could not be kept on disk ("), state["problem"])
        self.assertTrue(state["problem"].endswith("). The table still works."), state["problem"])
        answer = advindex.query(index, {"rows": "zones"})
        self.assertEqual((answer["total"], answer["index"]["problem"]), (4, state["problem"]))
        index.compact()
        self.assertIn("could not be kept on disk", index.state()["problem"])
        # When it can be kept again the sentence goes.
        os.remove(self.cache)
        report.set_label(os.path.join(self.runs, A1), "kept again")
        self.assertIsNone(index.refresh(force=True)["problem"])
        self.assertEqual([row["id"] for row in self.file()], [A1])

    def test_one_index_for_a_pair_of_folders(self):
        first = advindex.of(self.runs, self.cache)
        self.assertIs(advindex.of(self.runs, self.cache), first)
        self.assertIsNot(advindex.of(self.runs, os.path.join(self.work, "other")), first)
        advindex.forget()
        self.assertIsNot(advindex.of(self.runs, self.cache), first)


class Table(Runs):
    """The query, on the six runs with their frames read."""

    def setUp(self):
        super().setUp()
        self.index_ = self.all_read()

    def ask(self, **request):
        return advindex.query(self.index_, request)

    def keys(self, **request):
        return [row["key"] for row in self.ask(**request)["data"]]

    def rows(self, kind="zones"):
        """(key, the run's cells, the row's own cells) of every row, in the table's first order."""
        out = []
        for name in NEWEST_FIRST:
            entry = self.index_.entries[name]
            if kind == "runs":
                out.append((name, entry["run"], entry["run"]))
            else:
                out += [("%s#%d" % (name, zone["pass"]), entry["run"], zone) for zone in entry["zones"]]
        return out

    def expect(self, kind, passes, **filter_):
        """A filter's rows against the rows a plain loop finds."""
        found = self.keys(rows=kind, filters=[filter_])
        self.assertEqual(found, [key for key, run, own in self.rows(kind) if passes(run, own)], filter_)
        return found

    def test_the_first_answer(self):
        answer = self.ask()
        self.assertEqual(sorted(answer), ["base", "columns", "data", "index", "limit", "matched", "notes", "offset",
                                          "rows", "schema", "total"])
        self.assertEqual((answer["schema"], answer["rows"], answer["total"], answer["matched"], answer["offset"],
                          answer["limit"], answer["base"], answer["notes"]),
                         ("rbench-advanced-table-1", "runs", 6, 6, 0, 200, None, []))
        self.assertEqual(answer["index"], {"runs": 6, "read": 6, "building": False, "frames_read": 6,
                                           "frames_to_read": 0, "problem": None})
        self.assertEqual([column["id"] for column in answer["columns"]], advindex.DEFAULT_COLUMNS["runs"])
        self.assertEqual(answer["columns"][6], {"id": "fps", "title": "Frame rate", "unit": "fps", "type": "number",
                                                "level": "both", "group": "speed", "better": "higher"})
        self.assertEqual([row["key"] for row in answer["data"]], list(NEWEST_FIRST))
        newest = answer["data"][0]
        self.assertEqual(sorted(newest), ["cells", "frames_state", "key", "mode", "pass", "problem", "run", "runner",
                                          "scene", "status", "verdict", "zone"])
        self.assertEqual((newest["run"], newest["zone"], newest["pass"], newest["runner"], newest["status"],
                          newest["frames_state"], newest["problem"]), (S1, None, None, "spruce", "complete", "ready",
                                                                       None))
        self.assertEqual({(row["mode"], row["scene"]) for row in answer["data"]}, {("route", None)})
        cells = dict(zip(advindex.DEFAULT_COLUMNS["runs"], newest["cells"]))
        entry = self.index_.entries[S1]
        self.assertEqual((cells["created_utc"], cells["zones"], cells["fps"], cells["stutters"]),
                         ("2026-12-03T10:50:00Z", [1, 2], entry["run"]["fps"], entry["run"]["stutters"]))
        self.assertIsNone(cells["change_fps_pct"], "a change column without a base is empty")
        json.dumps(answer)
        zones = self.ask(rows="zones")
        self.assertEqual([column["id"] for column in zones["columns"]], advindex.DEFAULT_COLUMNS["zones"])
        self.assertEqual((zones["total"], zones["matched"]), (12, 12))
        self.assertEqual([(row["key"], row["zone"], row["pass"]) for row in zones["data"][:2]],
                         [(S1 + "#3", 1, 3), (S1 + "#4", 2, 4)])
        self.assertEqual(zones["data"][1]["cells"][4], 2, "a zone row shows its zone where a run row lists its zones")

    def test_run_cells_on_zone_rows_and_zone_cells_on_run_rows(self):
        columns = ["build_label", "zones", "cap_share_pct", "zone_name", "cond_preset", "fps_pooled"]
        run = self.ask(columns=columns, runs=[B1])["data"][0]["cells"]
        entry = self.index_.entries[B1]
        self.assertEqual(run, ["v1.1.0 (release, exe 1a1a1a1a)", [1, 2], None, None, entry["cond"][2],
                               entry["run"]["fps_pooled"]])
        zone = self.ask(rows="zones", columns=columns, runs=[B1])["data"][1]["cells"]
        self.assertEqual(zone, [run[0], [1, 2], entry["zones"][1]["cap_share_pct"], "downtown", run[4], run[5]])

    def test_number_filters(self):
        fps = sorted(own["fps"] for _key, _run, own in self.rows())
        low, high = fps[3], fps[8]
        for op, passes in (("gt", lambda value: value > low), ("ge", lambda value: value >= low),
                           ("lt", lambda value: value < low), ("le", lambda value: value <= low),
                           ("eq", lambda value: value == low), ("ne", lambda value: value != low)):
            found = self.expect("zones", lambda run, own: passes(own["fps"]), key="fps", op=op, value=low)
            self.assertTrue(0 < len(found) < 12, op)
        self.assertEqual(len(self.expect("zones", lambda run, own: low <= own["fps"] <= high, key="fps", op="between",
                                         value=[low, high])), 6)
        # A whole number and a figure of the run, on run rows.
        self.assertEqual(self.expect("runs", lambda run, own: run["stutters"] >= 4, key="stutters", op="ge", value=4),
                         [B1])
        # A zone of a run made before the readings were kept has no memory figure: it is unknown, and an unknown
        # cell passes no other word.
        old = [key for key, _run, own in self.rows() if own["vram_mb"] is None]
        self.assertEqual(old, [A1 + "#3", A1 + "#4"])
        self.assertEqual(self.keys(rows="zones", filters=[{"key": "vram_mb", "op": "unknown"}]), old)
        self.assertEqual(len(self.keys(rows="zones", filters=[{"key": "vram_mb", "op": "known"}])), 12 - len(old))
        for op, value in (("lt", 1e9), ("ne", 0), ("le", 1e9), ("between", [0, 1e9])):
            self.assertEqual(len(self.keys(rows="zones", filters=[{"key": "vram_mb", "op": op, "value": value}])),
                             12 - len(old), op)

    def test_text_filters(self):
        new = "v1.1.0 (release, exe 1a1a1a1a)"
        self.assertEqual(self.expect("runs", lambda run, own: run["build_label"] == new, key="build_label", op="is",
                                     value=new), [B3, B2, B1])
        self.assertEqual(self.expect("runs", lambda run, own: run["build_label"] != new, key="build_label",
                                     op="is_not", value=new), [S1, A2, A1])
        self.assertEqual(self.keys(filters=[{"key": "runner", "op": "in", "value": ["spruce", "birch"]}]), [S1])
        self.assertEqual(self.keys(filters=[{"key": "build_label", "op": "contains", "value": "V1.1"}]), [B3, B2, B1])
        self.assertEqual(self.keys(filters=[{"key": "verdict", "op": "is", "value": "invalid"}]), [B1])
        self.assertEqual(self.keys(filters=[{"key": "cond_preset", "op": "contains", "value": "b ("}]), [B3])
        # The kind of save in the setup's word: found by what the table shows.
        place, entry = report.KEY_FIELDS.index("save kind"), self.index_.entries[B2]
        held = entry["cond"]
        self.addCleanup(entry.update, cond=held)
        entry["cond"] = held[:place] + ("bundled",) + held[place + 1:]
        self.assertEqual(self.keys(filters=[{"key": "cond_save_kind", "op": "is", "value": "ready-made"}]), [B2])
        self.assertEqual(self.ask(columns=["cond_save_kind"], runs=[B2])["data"][0]["cells"], ["ready-made"])
        # No run of the set asked for a weather: the cell is unknown.
        self.assertEqual(self.keys(filters=[{"key": "weather", "op": "unknown"}]), list(NEWEST_FIRST))
        self.assertEqual(self.keys(filters=[{"key": "weather", "op": "known"}]), [])
        self.assertEqual(self.keys(filters=[{"key": "weather", "op": "is_not", "value": "rain"}]), [])
        self.assertEqual(self.keys(filters=[{"key": "label", "op": "known"}]), list(NEWEST_FIRST))
        # "in" takes whole texts: a part of a runner's id is no runner, and a longer text is none either.
        self.assertEqual(self.keys(filters=[{"key": "runner", "op": "in", "value": ["spru", "alde"]}]), [])
        self.assertEqual(self.keys(filters=[{"key": "runner", "op": "in", "value": ["spruce-2", "an alder"]}]), [])
        # A cell that is "" is unknown: it passes "unknown" and no other word, "is not" included.
        blank = self.held([variant(self.index_.entries[A1], "r1", "2026-12-01T00:00:00Z", label=""),
                           variant(self.index_.entries[A1], "r2", "2026-12-02T00:00:00Z", label="kept")])
        for op, value, found in (("is_not", "kept", []), ("is_not", "other", ["r2"]), ("contains", "", ["r2"]),
                                 ("unknown", None, ["r1"]), ("known", None, ["r2"])):
            rows = advindex.query(blank, {"filters": [{"key": "label", "op": op, "value": value}]})["data"]
            self.assertEqual([row["key"] for row in rows], found, op)

    def test_time_filters(self):
        early = self.held([variant(self.index_.entries[A1], "20261202T235959Z-alder-a", "2026-12-02T23:59:59Z"),
                           variant(self.index_.entries[A1], "20261204T000000Z-alder-a", "2026-12-04T00:00:00Z")]
                          + list(self.index_.entries.values()))

        def keys(op, value):
            return [row["key"] for row in advindex.query(early, {"filters": [
                {"key": "created_utc", "op": op, "value": value}]})["data"]]
        day = list(NEWEST_FIRST)
        self.assertEqual(keys("ge", "2026-12-03"), ["20261204T000000Z-alder-a"] + day)
        self.assertEqual(keys("le", "2026-12-03"), day + ["20261202T235959Z-alder-a"], "until a day: the whole day")
        self.assertEqual(keys("between", ["2026-12-03", "2026-12-03"]), day)
        self.assertEqual(keys("ge", "2026-12-03T10:30:00Z"), ["20261204T000000Z-alder-a", S1, B3, B2])
        self.assertEqual(keys("le", "2026-12-03T10:30:00Z"), [B2, A2, B1, A1, "20261202T235959Z-alder-a"])
        self.assertEqual(keys("between", ["2026-12-03T10:10:00Z", "2026-12-03T10:20:00Z"]), [A2, B1])
        self.assertEqual(len(keys("known", None)), 8)

    def test_list_filters(self):
        self.assertEqual(self.keys(filters=[{"key": "zones", "op": "has", "value": 2}]), list(NEWEST_FIRST))
        self.assertEqual(self.keys(filters=[{"key": "zones", "op": "has", "value": "2"}]), list(NEWEST_FIRST))
        self.assertEqual(self.keys(filters=[{"key": "zones", "op": "has", "value": 3}]), [])
        self.assertEqual(self.keys(filters=[{"key": "zones", "op": "has_not", "value": 3}]), list(NEWEST_FIRST))
        self.assertEqual(self.keys(filters=[{"key": "fails", "op": "has", "value": "clean.pipelines"}]), [B1])
        # A run without a failed check does not hold this one either; its list is unknown all the same.
        self.assertEqual(self.keys(filters=[{"key": "fails", "op": "has_not", "value": "clean.pipelines"}]),
                         [S1, B3, B2, A2, A1])
        self.assertEqual(self.keys(filters=[{"key": "fails", "op": "known"}]), [B1])
        # "has" asks for a whole value of the list: a part of a check's name is no check.
        self.assertEqual(self.keys(filters=[{"key": "fails", "op": "has", "value": "clean"}]), [])
        self.assertEqual(self.keys(filters=[{"key": "fails", "op": "has_not", "value": "clean"}]), list(NEWEST_FIRST))
        self.assertEqual(self.keys(filters=[{"key": "zones", "op": "has", "value": 12}]), [])
        self.assertEqual(self.keys(filters=[{"key": "fails", "op": "unknown"}]), [S1, B3, B2, A2, A1])
        self.assertEqual(self.keys(rows="zones", runs=[B1],
                                   filters=[{"key": "present_modes", "op": "has",
                                             "value": "Hardware: Independent Flip"}]), [B1 + "#3", B1 + "#4"])

    def test_the_bool_filter(self):
        self.assertEqual(self.keys(filters=[{"key": "warm_lap", "op": "is", "value": True}]), list(NEWEST_FIRST))
        self.assertEqual(self.keys(filters=[{"key": "warm_lap", "op": "is", "value": False}]), [])
        self.assertEqual(self.keys(filters=[{"key": "practice", "op": "is", "value": False}]), list(NEWEST_FIRST))
        # Whether the frame file was read during the run is not known of these runs: neither yes nor no.
        for value in (True, False):
            self.assertEqual(self.keys(filters=[{"key": "live_frames_read", "op": "is", "value": value}]), [])

    def test_all_filters_must_hold(self):
        self.assertEqual(self.keys(filters=[{"key": "runner", "op": "is", "value": "alder"},
                                            {"key": "preset", "op": "is", "value": "a"},
                                            {"key": "repeat", "op": "eq", "value": 2}]), [B2, A2])

    def test_unknown_cells_sort_last_both_ways(self):
        known = [(own["vram_mb"], place, key) for place, (key, _run, own) in enumerate(self.rows())
                 if own["vram_mb"] is not None]
        unknown = [key for key, _run, own in self.rows() if own["vram_mb"] is None]
        self.assertEqual((len(known), len(unknown)), (10, 2))
        # Rows of one value keep their first order (newest run first, then by pass) in both directions.
        for direction, ordered in (("asc", sorted(known, key=lambda item: (item[0], item[1]))),
                                   ("desc", sorted(known, key=lambda item: (-item[0], item[1])))):
            self.assertEqual(self.keys(rows="zones", sort=[{"key": "vram_mb", "dir": direction}]),
                             [key for _value, _place, key in ordered] + unknown, direction)
        self.assertEqual(self.keys(sort=[{"key": "weather", "dir": "desc"}]), list(NEWEST_FIRST))

    def test_equal_rows_keep_newest_first(self):
        for direction in ("asc", "desc"):
            found = self.keys(rows="zones", sort=[{"key": "runner", "dir": direction}])
            alder = [key for key, run, _own in self.rows() if run["runner"] == "alder"]
            spruce = [key for key, run, _own in self.rows() if run["runner"] == "spruce"]
            self.assertEqual(found, alder + spruce if direction == "asc" else spruce + alder)
            self.assertEqual(alder[:4], [B3 + "#3", B3 + "#4", B2 + "#3", B2 + "#4"], "newest run first, then by pass")

    def test_up_to_three_sort_keys(self):
        found = self.keys(sort=[{"key": "runner", "dir": "asc"}, {"key": "preset", "dir": "desc"},
                                {"key": "fps", "dir": "asc"}])
        fps = {name: self.index_.entries[name]["run"]["fps"] for name in ALL}
        self.assertEqual(found, [B3] + sorted((A1, A2, B1, B2), key=fps.get) + [S1])
        # Text is sorted without regard to case.
        mixed = self.held([variant(self.index_.entries[A1], "r%d" % place, "2026-12-0%dT00:00:00Z" % place, label=label)
                           for place, label in enumerate(("beta", "Alpha", "", "alpha", "Beta"), 1)])
        by_label = advindex.query(mixed, {"sort": [{"key": "label", "dir": "asc"}]})["data"]
        self.assertEqual([row["key"] for row in by_label], ["r4", "r2", "r5", "r1", "r3"])

    def test_offset_and_limit(self):
        self.assertEqual(self.keys(limit=2), [S1, B3])
        answer = self.ask(offset=4, limit=5)
        self.assertEqual(([row["key"] for row in answer["data"]], answer["matched"], answer["total"],
                          answer["offset"], answer["limit"]), ([B1, A1], 6, 6, 4, 5))
        self.assertEqual(self.keys(offset=6), [])
        self.assertEqual(self.ask(limit=0)["data"], [])
        self.assertEqual(self.ask(limit=5000)["limit"], advindex.MAX_LIMIT)

    def test_the_search_text(self):
        self.assertEqual(self.keys(q="SPRUCE"), [S1])
        self.assertEqual(self.keys(q="v1.0.0"), [A2, A1])
        self.assertEqual(self.keys(q=" alder-b "), [B3], "in the run id")
        self.assertEqual(self.keys(q="constructed"), list(NEWEST_FIRST), "in the label")
        answer = self.ask(rows="zones", q="spruce")
        self.assertEqual((answer["matched"], answer["total"]), (2, 12))
        self.assertEqual(self.keys(q="no such thing"), [])
        # The runner's name and its id are looked in too, where the run's id names neither.
        named = self.held([variant(self.index_.entries[A1], "r1", "2026-12-01T00:00:00Z", runner="oak",
                                   runner_name="Evergreen Port"),
                           variant(self.index_.entries[A1], "r2", "2026-12-02T00:00:00Z")])
        for needle, found in (("evergreen", ["r1"]), ("OAK", ["r1"]), ("alder", ["r2"])):
            self.assertEqual([row["key"] for row in advindex.query(named, {"q": needle})["data"]], found, needle)

    def test_only_these_runs(self):
        answer = self.ask(runs=[A1, "20991231T000000Z-none-a", S1])
        self.assertEqual(([row["key"] for row in answer["data"]], answer["total"]), ([S1, A1], 2))
        self.assertEqual(self.ask(rows="zones", runs=[B1])["total"], 2)
        self.assertEqual(self.ask(runs=[])["data"], [])

    def test_every_refusal(self):
        price = {"key": "price", "op": "gt", "value": 1}
        for request, sentence in (
                ({"rows": "passes"}, "rows must be runs or zones"),
                ({"columns": ["price"]}, "there is no column 'price'"),
                ({"columns": "fps"}, "columns must be a list of at most 100 column ids"),
                ({"columns": [7]}, "there is no column 7"),
                ({"filters": [price]}, "there is no column 'price'"),
                ({"filters": [{"key": "fps", "op": "contains", "value": "6"}]},
                 "fps cannot be filtered with 'contains' (it takes: gt, ge, lt, le, eq, ne, between, known, unknown)"),
                ({"filters": [{"key": "spark_ms", "op": "known"}]},
                 "spark_ms cannot be filtered with 'known' (it takes: nothing)"),
                ({"filters": [{"key": "fps", "op": "gt", "value": "60"}]}, "fps gt needs a number, not '60'"),
                ({"filters": [{"key": "fps", "op": "gt", "value": True}]}, "fps gt needs a number, not True"),
                # What a JSON body can also hold: NaN, an infinity, a whole number no float can hold.
                ({"filters": [{"key": "fps", "op": "gt", "value": float("nan")}]}, "fps gt needs a number, not nan"),
                ({"filters": [{"key": "fps", "op": "le", "value": float("-inf")}]}, "fps le needs a number, not -inf"),
                ({"filters": [{"key": "fps", "op": "between", "value": [1, 10 ** 400]}]},
                 "fps between needs a number, not 1" + "0" * 36 + "..."),
                ({"filters": [{"key": "fps", "op": "between", "value": [1]}]},
                 "fps between needs a list of two values"),
                ({"filters": [{"key": "runner", "op": "is", "value": 5}]}, "runner is needs text, not 5"),
                ({"filters": [{"key": "runner", "op": "in", "value": []}]}, "runner in needs a list of 1 to 200 texts"),
                ({"filters": [{"key": "created_utc", "op": "ge", "value": 20261203}]},
                 "created_utc ge needs text, not 20261203"),
                ({"filters": [{"key": "warm_lap", "op": "is", "value": "yes"}]},
                 "warm_lap is needs true or false, not 'yes'"),
                ({"filters": [{"key": "zones", "op": "has", "value": [1]}]}, "zones has needs one value, not [1]"),
                ({"filters": ["fps > 60"]}, "a filter needs key (a column), op (a word) and value"),
                ({"filters": [dict(price, colour="red")]}, "a filter needs key (a column), op (a word) and value"),
                ({"filters": [{"key": "fps", "op": "known"}] * 31}, "filters must be a list of at most 30 filters"),
                ({"sort": [{"key": "fps"}]}, "a sort entry needs key (a column) and dir (asc or desc)"),
                ({"sort": [{"key": "price", "dir": "asc"}]}, "a sort entry needs key (a column) and dir (asc or desc)"),
                ({"sort": [{"key": "fps", "dir": "up"}]}, "a sort entry needs key (a column) and dir (asc or desc)"),
                ({"sort": [{"key": "spark_ms", "dir": "asc"}]}, "spark_ms cannot be sorted by"),
                ({"sort": [{"key": "fps", "dir": "asc"}] * 4}, "sort must be a list of at most 3 entries"),
                ({"limit": -1}, "limit must be a whole number of 0 or more"),
                ({"limit": 2.5}, "limit must be a whole number of 0 or more"),
                ({"offset": "3"}, "offset must be a whole number of 0 or more"),
                ({"offset": True}, "offset must be a whole number of 0 or more"),
                ({"q": 7}, "q must be text"),
                ({"runs": "all"}, "runs must be a list of at most 5000 run ids"),
                ({"runs": [1]}, "runs must be a list of at most 5000 run ids"),
                ({"base": "previous"}, "base must be a run, a build, previous or build_before"),
                ({"base": {"kind": "best"}}, "base must be a run, a build, previous or build_before"),
                ({"base": {"kind": "build", "runner": ["alder"], "build": "rel-v1.0.0-0a0a0a0a"}},
                 "base: runner and build must be a runner id and a build key"),
                ({"base": {"kind": "build", "runner": "alder", "build": {"key": 1}}},
                 "base: runner and build must be a runner id and a build key"),
                ({"base": {"kind": "build", "runner": "alder"}},
                 "base: runner and build must be a runner id and a build key"),
                ({"colour": "red", "fresh": True}, "unknown key(s) in the query: colour, fresh"),
                ({"filters": [{"key": "change_fps_pct", "op": "le", "value": -3}]},
                 "a change against the base can only be filtered or sorted by when a base is chosen"),
                ({"sort": [{"key": "change_word", "dir": "asc"}]},
                 "a change against the base can only be filtered or sorted by when a base is chosen")):
            with self.subTest(request=request):
                with self.assertRaises(advindex.UsageError) as caught:
                    advindex.query(self.index_, request)
                self.assertEqual(str(caught.exception), sentence)
        with self.assertRaises(advindex.UsageError) as caught:
            advindex.query(self.index_, ["rows"])
        self.assertEqual(str(caught.exception), "a table query must be a JSON object")
        for base, sentence in (({"kind": "run", "id": "20991231T000000Z-none-a"}, "no run '20991231T000000Z-none-a'"),
                               ({"kind": "run"}, "no run None"),
                               ({"kind": "build", "runner": "alder", "build": "rel-v9"},
                                "The build rel-v9 of alder has no valid flight to set rows against.")):
            with self.assertRaises(advindex.NotFound) as caught:
                self.ask(base=base)
            self.assertEqual(str(caught.exception), sentence)

    def test_the_notes(self):
        frames = ("Stutters, time lost to stutters and unevenness need every frame of a run. rbench has not read the "
                  "frames of some of these runs yet.")
        memory = ("Runs made before this version of rbench kept the highest memory values of the whole run only, "
                  "not of each zone.")
        report_ = ("The game's log of some of these runs has no report that rbench can read, so their shader "
                   "figures are not known.")
        few = "Too few frames were recorded in this zone to say anything about it."
        fresh = self.held([variant(self.index_.entries[A1], "r1", "2026-12-01T00:00:00Z"),
                           dict(variant(self.index_.entries[B1], "r2", "2026-12-02T00:00:00Z"), frames=None)])

        def notes(index, **request):
            return advindex.query(index, request)["notes"]
        # Each sentence only when a row of the answer needs it, and only for a column that was asked for.
        self.assertEqual(notes(fresh, columns=["fps", "stutters"]), [frames])
        self.assertEqual(notes(fresh, columns=["spark_ms"]), [frames])
        self.assertEqual(notes(fresh, columns=["fps"]), [])
        self.assertEqual(notes(fresh, columns=["stutters"], runs=["r1"]), [])
        self.assertEqual(notes(fresh, columns=["stutters"], limit=1), [frames])
        self.assertEqual(notes(fresh, columns=["stutters"], offset=1), [])
        self.assertEqual(notes(self.index_, rows="zones", columns=["vram_mb"]), [memory])
        self.assertEqual(notes(self.index_, rows="zones", columns=["vram_mb"], runs=[B1, B2]), [])
        self.assertEqual(notes(self.index_, columns=["vram_mb"]), [], "a run row has the run's highest values")
        silent = self.held([variant(self.index_.entries[A1], "r1", zone_cells=dict.fromkeys(advindex.LOG_COLUMNS),
                                    **dict.fromkeys(advindex.LOG_COLUMNS))])
        self.assertEqual(notes(silent, columns=["shader_reports", "hitch_lines"]), [report_])
        self.assertEqual(notes(silent, rows="zones", columns=["shader_most"]), [report_])
        self.assertEqual(notes(silent, columns=["fps"]), [])
        self.assertEqual(notes(self.index_, columns=["shader_reports"]), [])
        thin = self.held([variant(self.index_.entries[A1], "r1", zone_cells={"few_frames": True})])
        self.assertEqual(notes(thin, rows="zones", columns=["fps"]), [few])
        self.assertEqual(notes(thin, rows="runs", columns=["fps"]), [])

    def test_every_column_has_a_title(self):
        self.assertEqual(len(advindex.COLUMNS), 100)
        ids = [column["id"] for column in advindex.COLUMNS]
        self.assertEqual(len(set(ids)), 100)
        groups = [group for group, _title in advindex.GROUPS]
        for column in advindex.COLUMNS:
            with self.subTest(column=column["id"]):
                self.assertEqual(sorted(column), ["better", "group", "id", "level", "title", "type", "unit"])
                title = column["title"]
                self.assertTrue(title[:1].isupper() or title[:1].isdigit(), title)
                self.assertNotIn("_", title)
                self.assertFalse([name for name in ("alder", "birch", "spruce") if name in title.lower()])
                self.assertIn(column["type"], advindex.OPS)
                self.assertIn(column["level"], ("run", "zone", "both"))
                self.assertIn(column["group"], groups)
                self.assertIn(column["better"], ("higher", "lower", None))
        # A reading of the memory is a "reading" on the page, and fake mode is the app's own word.
        titles = {column["id"]: column["title"] for column in advindex.COLUMNS}
        self.assertEqual((titles["memory_looks"], titles["practice"], titles["live_frames_read"], titles["live_asked"]),
                         ("Memory readings", "Fake mode run", "Frame file read during the run", "Live view: requests"))
        self.assertEqual([name for name in advindex.EXPLAIN if name not in ids], [])
        for name, sentence in advindex.EXPLAIN.items():
            self.assertTrue((sentence[:1].isupper() or sentence[:1].isdigit()) and sentence.endswith("."), name)
        self.assertIn("more than 2 times", advindex.EXPLAIN["stutters"])
        # The page shows every time as the PC's own: a column that is a time says so, and nothing of UTC.
        for name in (column["id"] for column in advindex.COLUMNS if column["type"] == "time"):
            self.assertNotIn("UTC", titles[name] + advindex.EXPLAIN[name])
            self.assertIn("in this PC's own time", advindex.EXPLAIN[name])
        self.assertEqual(advindex.EXPLAIN["practice"], "A run of fake mode: nothing was measured.")
        for rows in ("runs", "zones"):
            self.assertEqual(len(advindex.DEFAULT_COLUMNS[rows]), 18)
            self.assertEqual([name for name in advindex.DEFAULT_COLUMNS[rows] if name not in ids], [])

    def test_the_columns_are_those_of_the_example(self):
        example = load_json(os.path.join(EXAMPLES, "columns.json"))["answer"]
        self.assertEqual(example["columns"], list(advindex.COLUMNS))
        self.assertEqual(example["explain"], advindex.EXPLAIN)
        self.assertEqual(example["defaults"], advindex.DEFAULT_COLUMNS)
        self.assertEqual(example["frames_states"], advindex.FRAMES_STATES)
        self.assertEqual(example["groups"], [list(group) for group in advindex.GROUPS])
        self.assertEqual(example["ops"], {kind: list(words) for kind, words in advindex.OPS.items()})

    def test_the_page_knows_the_figures_that_need_every_frame(self):
        """The table pane offers "Read the frames of N runs" when one of these columns is shown. It keeps their
        ids itself (the columns answer does not say it per column): they must be the ones the engine's note is
        about."""
        with open(os.path.join(os.path.dirname(TESTS), "rbench", "web", "advtable.js"), encoding="utf-8") as handle:
            found = re.search(r"const FRAME_FIGURES = \[([^\]]*)\]", handle.read())
        self.assertIsNotNone(found, "advtable.js names the figures that need every frame")
        self.assertEqual(sorted(re.findall(r'"(\w+)"', found.group(1))),
                         sorted(advindex.FRAME_COLUMNS + ("spark_ms",)))


class Change(Runs):
    """The change against a base: the figures, the word and what must be said beside it."""

    def setUp(self):
        super().setUp()
        self.index_ = self.all_read()
        self.entries = self.index_.entries

    def changes(self, index=None, rows="runs", **request):
        answer = advindex.query(index or self.index_, dict(request, rows=rows))
        return {row["key"]: row["change"] for row in answer["data"]}, answer["base"]

    def figure(self, run_id, name, zone=None):
        entry = self.entries[run_id]
        return (entry["run"] if zone is None else entry["zones"][zone - 1])[name]

    def v100(self, zone=None):
        """What a change says it was set against when that is the build v1.0.0: its two flights, and how far they
        lie apart in per cent of their median (of one zone for a zone row)."""
        def spread(name):
            low, high = sorted(self.figure(run_id, name, zone) for run_id in (A1, A2))
            return round(100.0 * (high - low) / ((low + high) / 2.0), 1)
        return {"kind": "build", "runner": "alder", "build": "rel-v1.0.0-0a0a0a0a",
                "build_label": "v1.0.0 (release, exe 0a0a0a0a)", "runs": 2, "spread_fps_pct": spread("fps"),
                "spread_p50_pct": spread("p50_ms")}

    def test_against_a_run(self):
        changes, base = self.changes(base={"kind": "run", "id": A1})
        against = {"kind": "run", "id": A1, "runner": "alder", "build": "rel-v1.0.0-0a0a0a0a",
                   "build_label": "v1.0.0 (release, exe 0a0a0a0a)", "created_utc": "2026-12-03T10:00:00Z"}
        self.assertEqual(base, against)
        self.assertEqual(changes[A1], {"fps_pct": 0.0, "p50_pct": 0.0, "low_pct": 0.0, "word": "the base",
                                       "marked": False, "why": [], "against": against})
        for run_id, word, why in ((B2, "faster", []), (B3, "faster", [PRESET_DIFFERS]), (B1, "faster", [INVALID]),
                                  (A2, "within the noise", []), (S1, "slower", [])):
            with self.subTest(run=run_id):
                self.assertEqual(changes[run_id], {
                    "fps_pct": percent(self.figure(run_id, "fps"), self.figure(A1, "fps")),
                    "p50_pct": percent(self.figure(run_id, "p50_ms"), self.figure(A1, "p50_ms")),
                    "low_pct": percent(self.figure(run_id, "low_1pct_fps"), self.figure(A1, "low_1pct_fps")),
                    "word": word, "marked": bool(why), "why": why, "against": against})
        self.assertGreater(changes[B2]["fps_pct"], 10.0)
        self.assertLess(changes[B2]["p50_pct"], -10.0)
        self.assertLess(abs(changes[A2]["fps_pct"]), 3.0)
        # A zone row stands against the same zone of the base.
        zones, _base = self.changes(rows="zones", base={"kind": "run", "id": A1}, runs=[B2, A1])
        self.assertEqual(zones[B2 + "#4"]["fps_pct"], percent(self.figure(B2, "fps", 2), self.figure(A1, "fps", 2)))
        self.assertEqual(zones[B2 + "#3"]["p50_pct"],
                         percent(self.figure(B2, "p50_ms", 1), self.figure(A1, "p50_ms", 1)))
        self.assertEqual([zones[A1 + "#%d" % number]["word"] for number in (3, 4)], ["the base", "the base"])

    def test_the_change_columns_are_the_change(self):
        answer = advindex.query(self.index_, {"base": {"kind": "run", "id": A1}, "columns": [
            "change_fps_pct", "change_p50_pct", "change_low_pct", "change_word"]})
        for row in answer["data"]:
            change = row["change"]
            self.assertEqual(row["cells"], [change["fps_pct"], change["p50_pct"], change["low_pct"], change["word"]])
        # They can be filtered and sorted by, over all rows and not only those shown.
        slower = advindex.query(self.index_, {"base": {"kind": "run", "id": B2}, "limit": 2,
                                              "filters": [{"key": "change_word", "op": "is", "value": "slower"}],
                                              "sort": [{"key": "change_fps_pct", "dir": "asc"}]})
        self.assertEqual(([row["key"] for row in slower["data"]], slower["matched"]),
                         (sorted((S1, A1, A2), key=lambda run_id: self.figure(run_id, "fps"))[:2], 3))
        fastest = advindex.query(self.index_, {"base": {"kind": "run", "id": A1}, "limit": 1,
                                               "sort": [{"key": "change_fps_pct", "dir": "desc"}]})
        self.assertEqual(fastest["data"][0]["key"], B3)
        # A row with nothing to set against has no figure: it comes last in both directions.
        for direction in ("asc", "desc"):
            keys = [row["key"] for row in advindex.query(self.index_, {
                "base": {"kind": "previous"}, "sort": [{"key": "change_fps_pct", "dir": direction}]})["data"]]
            self.assertEqual(keys[-3:], [S1, B1, A1], direction)

    def test_a_build_is_the_median_of_its_flights(self):
        base_build = {"kind": "build", "runner": "alder", "build": "rel-v1.0.0-0a0a0a0a"}
        changes, base = self.changes(base=base_build)
        middle = {name: (self.figure(A1, name) + self.figure(A2, name)) / 2
                  for name in ("fps", "p50_ms", "low_1pct_fps")}
        self.assertEqual(changes[B2]["fps_pct"], percent(self.figure(B2, "fps"), middle["fps"]))
        self.assertEqual(changes[B2]["p50_pct"], percent(self.figure(B2, "p50_ms"), middle["p50_ms"]))
        self.assertEqual(changes[B2]["low_pct"], percent(self.figure(B2, "low_1pct_fps"), middle["low_1pct_fps"]))
        self.assertEqual((changes[B2]["word"], changes[B2]["marked"]), ("faster", False))
        # A flight of the build itself is set against the build's medians like every other row.
        self.assertEqual(changes[A1]["fps_pct"], percent(self.figure(A1, "fps"), middle["fps"]))
        self.assertEqual(changes[A1]["word"], "within the noise")
        zones, _base = self.changes(rows="zones", base=base_build, runs=[B2])
        self.assertEqual(zones[B2 + "#4"]["fps_pct"], percent(
            self.figure(B2, "fps", 2), (self.figure(A1, "fps", 2) + self.figure(A2, "fps", 2)) / 2))
        # With three flights the median is the middle one; an invalid flight and one without figures are left out.
        more = self.held(list(self.entries.values()) + [
            variant(self.entries[A1], "20261203T110000Z-alder-a", "2026-12-03T11:00:00Z", fps=70.0),
            variant(self.entries[A1], "20261203T111000Z-alder-a", "2026-12-03T11:10:00Z", fps=10.0, verdict="invalid"),
            variant(self.entries[A1], "20261203T112000Z-alder-a", "2026-12-03T11:20:00Z", fps=None, zone_cells={
                "fps": None})])
        changes, base = self.changes(more, base=base_build)
        highest = max(self.figure(A1, "fps"), self.figure(A2, "fps"))
        self.assertEqual(changes[B3]["fps_pct"], percent(self.figure(B3, "fps"), highest))
        self.assertEqual(base["runs"], 3)

    def test_a_build_base_says_how_many_runs(self):
        changes, base = self.changes(base={"kind": "build", "runner": "alder", "build": "rel-v1.0.0-0a0a0a0a"})
        against = self.v100()
        self.assertEqual(base, against)
        self.assertEqual({key: change["against"] for key, change in changes.items()}, dict.fromkeys(ALL, against))
        # The newer build has one valid flight under its usual conditions: the invalid one does not count, and the
        # flight of another preset would not be ranked with it. One flight has no spread.
        _changes, base = self.changes(base={"kind": "build", "runner": "alder", "build": "rel-v1.1.0-1a1a1a1a"})
        self.assertEqual((base["runs"], base["spread_fps_pct"], base["spread_p50_pct"]), (1, None, None))

    def test_a_build_base_says_how_far_its_flights_lie_apart(self):
        """The noise a change must clear is what the base build's own flights differ by, where that is more than
        Compare's 3 %: one flight of another day can make a real change read "within the noise". The change says
        the figure, so that the page can say why: of the whole flight for a run row, of the zone for a zone row."""
        entries = [variant(self.entries[A1], "r1", "2026-12-01T00:00:00Z", fps=100.0, p50_ms=10.0, build="rel-x",
                           zone_cells={"fps": 100.0, "p50_ms": 10.0}),
                   variant(self.entries[A1], "r2", "2026-12-02T00:00:00Z", fps=110.0, p50_ms=9.0, build="rel-x",
                           zone_cells={"fps": 120.0, "p50_ms": 8.0}),
                   variant(self.entries[A1], "r3", "2026-12-03T00:00:00Z", fps=112.0, p50_ms=8.8, build="rel-y",
                           zone_cells={"fps": 112.0, "p50_ms": 8.8})]
        index = self.held(entries)
        base = {"kind": "build", "runner": "alder", "build": "rel-x"}
        changes, said = self.changes(index, base=base)
        against = changes["r3"]["against"]
        self.assertEqual((changes["r3"]["word"], against["runs"], against["spread_fps_pct"], against["spread_p50_pct"]),
                         ("within the noise", 2, round(100.0 * 10.0 / 105.0, 1), round(100.0 * 1.0 / 9.5, 1)))
        self.assertEqual((said["spread_fps_pct"], said["spread_p50_pct"]), (9.5, 10.5))
        zones, _said = self.changes(index, rows="zones", base=base, runs=["r3"])
        for change in zones.values():
            self.assertEqual((change["word"], change["against"]["spread_fps_pct"], change["against"]["spread_p50_pct"]),
                             ("within the noise", round(100.0 * 20.0 / 110.0, 1), round(100.0 * 2.0 / 9.0, 1)))
        # A run as the base has no flights to differ: it says nothing of a spread.
        changes, said = self.changes(index, base={"kind": "run", "id": "r1"})
        self.assertNotIn("spread_fps_pct", changes["r3"]["against"])
        self.assertNotIn("spread_fps_pct", said)
        # A zone the base build did not fly has no spread to tell of.
        other = variant(self.entries[A1], "r4", "2026-12-04T00:00:00Z", build="rel-y")
        other["zones"][1]["zone"] = 5
        zones, _said = self.changes(self.held(entries + [other]), rows="zones", base=base, runs=["r4"])
        lone = [change for change in zones.values() if change["why"] == ["The base did not fly zone 5."]]
        self.assertEqual([(change["against"]["spread_fps_pct"], change["against"]["runs"]) for change in lone],
                         [(None, 2)])

    def flights(self, *made):
        """Flights of the build rel-x made in memory, each (id, day of December, job, frame rate, other cells),
        and one flight of the newer build rel-y at 112 fps ("row"): an index that holds them."""
        entries = [variant(self.entries[A1], run_id, "2026-12-%02dT00:00:00Z" % day, fps=fps, p50_ms=1000.0 / fps,
                           build="rel-x", job=job, zone_cells={"fps": fps, "p50_ms": 1000.0 / fps}, **dict(more))
                   for run_id, day, job, fps, more in made]
        entries.append(variant(self.entries[A1], "row", "2026-12-28T00:00:00Z", fps=112.0, p50_ms=1000.0 / 112.0,
                               build="rel-y", job="J-row", zone_cells={"fps": 112.0, "p50_ms": 1000.0 / 112.0}))
        return self.held(entries)

    def against_x(self, index, rows="runs"):
        changes, base = self.changes(index, rows=rows, base={"kind": "build", "runner": "alder", "build": "rel-x"},
                                     runs=["row"])
        return changes, base

    def test_a_build_is_the_repeats_of_its_newest_job_as_compare_takes_them(self):
        """Not every valid flight of the build ever flown: an old job at another frame rate moved the median and
        widened the noise until a gain of 11 % read "within the noise". The Compare tab takes a build's last job
        with all its repeats when no run is chosen, and this page takes the same runs by the same function."""
        made = [("old1", 1, "J-old", 60.0, {}), ("old2", 2, "J-old", 63.0, {}),
                ("new1", 20, "J-new", 100.0, {}), ("new2", 21, "J-new", 102.0, {})]
        index = self.flights(*made)
        changes, base = self.against_x(index)
        self.assertEqual((base["runs"], base["spread_fps_pct"]), (2, round(100.0 * 2.0 / 101.0, 1)))
        slow, quick = 1000.0 / 100.0, 1000.0 / 102.0                # the two median frame times
        self.assertEqual(base["spread_p50_pct"], round(100.0 * (slow - quick) / ((slow + quick) / 2), 1))
        self.assertEqual((changes["row"]["fps_pct"], changes["row"]["word"]), (percent(112.0, 101.0), "faster"))
        self.assertEqual(changes["row"]["against"], base)
        # ... of each zone too
        zones, _base = self.against_x(index, rows="zones")
        for change in zones.values():
            self.assertEqual((change["fps_pct"], change["word"], change["against"]["runs"],
                              change["against"]["spread_fps_pct"]), (percent(112.0, 101.0), "faster", 2, 2.0))
        # Without the old job nothing changes: it does not count.
        alone, base_alone = self.against_x(self.flights(*made[2:]))
        self.assertEqual((alone["row"], base_alone), (changes["row"], base))
        # The runs are those of Compare's own function, asked for this build's flights, newest first.
        rows = [{"id": run_id, "runner": "alder", "verdict": "valid_with_warnings", "mode": "route", "start": "save",
                 "status": "complete", "job": job} for run_id, _day, job, _fps, _more in reversed(made)]
        self.assertEqual(report.latest_repeats(rows), ["new2", "new1"])
        # A flight of the old job is set against the newest job like any other row.
        changes, _base = self.changes(index, base={"kind": "build", "runner": "alder", "build": "rel-x"})
        self.assertEqual((changes["old1"]["fps_pct"], changes["old1"]["word"]), (percent(60.0, 101.0), "slower"))
        # "The build before" is the same build, taken the same way.
        changes, _base = self.changes(index, base={"kind": "build_before"}, runs=["row"])
        self.assertEqual(changes["row"]["against"], base)

    def test_a_repeat_that_records_less_keeps_no_two_conditions_together(self):
        """Compare's rule for the repeats of a build (report.agreeing), asked of the same runs: a flight that does
        not record its weather agrees with each of two that differ in it, and the two are still no repeats."""
        place = report.KEY_FIELDS.index("weather")

        def flown(*weathers):
            index = self.flights(*[("new%d" % number, 20 + number, "J-new", 100.0 + number, {})
                                   for number in range(len(weathers))])
            for run_id, words in [("new%d" % number, words) for number, words in enumerate(weathers)] \
                    + [("row", "as the route sets it")]:
                conditions = list(index.entries[run_id]["cond"])
                conditions[place] = words
                index.entries[run_id]["cond"] = tuple(conditions)
            changes, base = self.against_x(index)
            return base["runs"], base["spread_fps_pct"], changes["row"]["fps_pct"], changes["row"]["why"]

        kept, changed = "as the route sets it", "changed during the flight (7, 8)"
        differs = ["Compare would not rank these two together. They differ in: weather."]
        # The two of the first weather are taken: 101 and 102 fps, not the flight between them and 100.
        self.assertEqual(flown(changed, kept, kept), (2, 1.0, percent(112.0, 101.5), []))
        self.assertEqual(flown(None, kept, changed), (2, 1.0, percent(112.0, 100.5), []))
        self.assertEqual(flown(None, changed, kept), (2, 1.0, percent(112.0, 100.5), differs))
        self.assertEqual(flown(None, changed, kept, kept), (3, 2.9, percent(112.0, 102.0), []))
        # What one of the flights records stands for the build, also when the first one records nothing.
        self.assertEqual(flown(None, changed), (2, 1.0, percent(112.0, 100.5), differs))
        self.assertEqual(flown(None, None), (2, 1.0, percent(112.0, 100.5), []))

    def test_a_warm_lap_is_named_and_not_the_route(self):
        """A run with the warm lap against a run, or a build, without it: the route's fingerprint differs, and the
        lap is why. A build as the base knows of its runs' lap too."""
        index = self.flights(("new1", 20, "J-new", 100.0, {}), ("new2", 21, "J-new", 102.0, {}))
        route, warm = report.KEY_FIELDS.index("route"), report.KEY_FIELDS.index("warm state")
        for run_id, lap in (("new1", "none"), ("new2", "none"), ("row", "warm lap")):
            conditions = list(index.entries[run_id]["cond"])
            conditions[route], conditions[warm] = "virage-reference (fingerprint %s)" % lap[:4], lap
            index.entries[run_id]["cond"] = tuple(conditions)
        why = ["Compare would not rank these two together. One was flown with the warm lap, the other without it."]
        changes, base = self.against_x(index)
        self.assertEqual((base["runs"], changes["row"]["why"]), (2, why))
        changes, _base = self.changes(index, base={"kind": "run", "id": "new1"}, runs=["row"])
        self.assertEqual(changes["row"]["why"], why)

    def test_a_build_whose_newest_job_has_no_valid_flight(self):
        """Compare goes by the newest VALID flight and takes that flight's job: so does a base build."""
        bad = {"verdict": "invalid"}
        cases = (
            # the newest job failed altogether: the job before it, which has valid flights
            ([("a1", 1, "J-a", 100.0, {}), ("a2", 2, "J-a", 102.0, {}), ("b1", 20, "J-b", 50.0, bad),
              ("b2", 21, "J-b", 51.0, bad)], 2, 101.0),
            # one valid repeat in the newest job: that one, and the invalid repeat is left out
            ([("a1", 1, "J-a", 100.0, {}), ("a2", 2, "J-a", 102.0, {}), ("b1", 20, "J-b", 50.0, bad),
              ("b2", 21, "J-b", 80.0, {})], 1, 80.0),
            # a run that no job flew is alone, also beside another such run
            ([("a1", 1, None, 100.0, {}), ("a2", 2, "J-a", 102.0, {}), ("b1", 20, None, 90.0, {})], 1, 90.0),
            # a repeat that is still being flown is not taken, nor one whose rbench was ended in the middle
            ([("a1", 1, "J-a", 100.0, {}), ("a2", 2, "J-a", 104.0, {}), ("a3", 3, "J-a", 300.0, {"status": "running"}),
              ("a4", 4, "J-a", 300.0, {"status": advindex.DID_NOT_END})], 2, 102.0),
            # a flight that started a new game counts only when the build has no valid flight from a save
            ([("a1", 1, "J-a", 100.0, {}), ("a2", 2, "J-a", 102.0, {}),
              ("b1", 20, "J-b", 70.0, {"start": runners.START_NEW_GAME})], 2, 101.0),
            ([("b1", 20, "J-b", 70.0, {"start": runners.START_NEW_GAME})], 1, 70.0),
        )
        for made, runs, median in cases:
            with self.subTest(flights=[item[0] for item in made]):
                changes, base = self.against_x(self.flights(*made))
                self.assertEqual((base["runs"], changes["row"]["fps_pct"]), (runs, percent(112.0, median)))
                if runs == 1:
                    self.assertEqual((base["spread_fps_pct"], base["spread_p50_pct"]), (None, None))
        # No valid flight at all: there is no such base, and the build before passes the build over.
        none = self.flights(("b1", 20, "J-b", 50.0, bad), ("b2", 21, "J-b", 51.0, bad))
        with self.assertRaises(advindex.NotFound):
            self.against_x(none)
        changes, _base = self.changes(none, base={"kind": "build_before"}, runs=["row"])
        self.assertEqual((changes["row"]["against"], changes["row"]["why"]), (None, [NOTHING]))

    def test_a_build_base_is_what_compare_shows_for_the_build(self):
        """On run folders, through both tabs' own code: the runs Compare picks when none is chosen, its median and
        its repeat spread of a build are the base build's on this page. An older job of the build, 30 % slower,
        is in neither."""
        runs = self.copy(A1, A2, B2)
        for number, source in enumerate((A1, A2)):
            old = "20261105T1%d0000Z-alder-a" % number
            shutil.copytree(os.path.join(self.made, source), os.path.join(runs, old))

            def earlier(run, old=old, number=number):
                run.update(id=old, created_utc="2026-11-05T1%d:00:00Z" % number,
                           job=dict(run["job"], id="J20261105T100000Z"))

            def slower(results):
                results["fps_mean_of_zones"] *= 0.7
                for part in [results["overall"]] + results["zones"]:
                    part.update(fps_mean=part["fps_mean"] * 0.7, frametime_p50_ms=part["frametime_p50_ms"] / 0.7)
            edit_json(os.path.join(runs, old, "run.json"), earlier)
            edit_json(os.path.join(runs, old, "results.json"), slower)
        index = self.index()
        index.refresh()
        self.assertEqual(len(index.entries), 5)
        picked = report.latest_repeats(report.list_runs(runs))
        self.assertEqual(sorted(picked), [A1, A2, B2])
        shown = report.compare_data([os.path.join(runs, run_id) for run_id in picked])
        build = next(item for item in shown["builds"] if item["build"] == "rel-v1.0.0-0a0a0a0a")
        self.assertEqual((build["n_used"], sorted(build["runs"])), (2, [A1, A2]))
        changes, base = self.changes(index, base={"kind": "build", "runner": "alder", "build": "rel-v1.0.0-0a0a0a0a"})
        self.assertEqual(base["runs"], build["n_used"])
        self.assertAlmostEqual(base["spread_fps_pct"], build["spread_pct"], delta=0.06)
        self.assertAlmostEqual(base["spread_p50_pct"], build["p50_spread_pct"], delta=0.06)
        cells = index.entries[B2]["run"]
        self.assertEqual(changes[B2]["fps_pct"], percent(cells["fps"], build["fps"]))
        self.assertEqual(changes[B2]["p50_pct"], percent(cells["p50_ms"], build["p50_ms"]))
        self.assertEqual(changes[B2]["low_pct"], percent(cells["low_1pct_fps"], build["low_1pct_fps"]))
        zones, _base = self.changes(index, rows="zones", runs=[B2],
                                    base={"kind": "build", "runner": "alder", "build": "rel-v1.0.0-0a0a0a0a"})
        for zone in index.entries[B2]["zones"]:
            theirs = next(item for item in build["zones"] if item["zone"] == zone["zone"])
            change = zones["%s#%d" % (B2, zone["pass"])]
            self.assertEqual(change["fps_pct"], percent(zone["fps"], theirs["fps"]))
            self.assertAlmostEqual(change["against"]["spread_fps_pct"], theirs["spread_pct"], delta=0.06)
        # The older job's flights are rows like any other: about 30 % slower than the build they belong to.
        self.assertEqual({changes[key]["word"] for key in changes if key.startswith("20261105")}, {"slower"})

    def older_flight(self, runs, source, slower=0.7, **more):
        """A copy of a run as a flight of five weeks before, in a job of its own and 30 % slower: the id."""
        old = "20261105T100000Z-alder-a"
        shutil.copytree(os.path.join(self.made, source), os.path.join(runs, old))

        def scaled(results):
            results["fps_mean_of_zones"] *= slower
            for part in [results["overall"]] + results["zones"]:
                part.update(fps_mean=part["fps_mean"] * slower, frametime_p50_ms=part["frametime_p50_ms"] / slower)
        edit_json(os.path.join(runs, old, "run.json"),
                  lambda run: run.update(id=old, created_utc="2026-11-05T10:00:00Z",
                                         job=dict(run["job"], id="J20261105T100000Z"), **more))
        edit_json(os.path.join(runs, old, "results.json"), scaled)
        return old

    def method_says(self, *sentences):
        """docs/method.md holds these sentences (its lines are broken where they are)."""
        with open(os.path.join(os.path.dirname(TESTS), "docs", "method.md"), encoding="utf-8") as handle:
            text = " ".join(handle.read().split())
        for sentence in sentences:
            self.assertIn(sentence, text)

    V110 = {"kind": "build", "runner": "alder", "build": "rel-v1.1.0-1a1a1a1a"}

    def test_a_build_whose_runs_in_the_newest_job_cannot_be_used_stands_on_its_last_valid_job(self):
        """The first corner in which the Compare tab with no run ticked shows something else for a build than this
        page takes as the base build, on run folders and through both tabs' own code. The runner's newest job
        holds one run of v1.1.0, which is invalid, beside two good runs of v1.0.0; v1.1.0 flew well five weeks
        before. Compare takes the newest job as a whole and has no figure for v1.1.0; the base build is the
        build's last job that has a valid flight. The method page says so."""
        runs = self.copy(A1, A2, B1)
        old = self.older_flight(runs, B2)
        index = self.index()
        index.refresh()
        picked = report.latest_repeats(report.list_runs(runs))
        self.assertEqual(sorted(picked), [A1, B1, A2])
        shown = report.compare_data([os.path.join(runs, run_id) for run_id in picked])
        build = next(item for item in shown["builds"] if item["build"] == self.V110["build"])
        self.assertEqual((build["n_used"], build["fps"]), (0, None))
        self.assertEqual([(item["build"], item["reason"]) for item in shown["not_ranked"]],
                         [(self.V110["build"], "not ranked: none of its runs is usable (see excluded)")])
        changes, base = self.changes(index, base=self.V110)
        self.assertEqual((base["kind"], base["runs"]), ("build", 1))
        self.assertEqual((changes[old]["fps_pct"], changes[old]["word"]), (0.0, "within the noise"))
        self.assertEqual(changes[B1]["fps_pct"], percent(index.entries[B1]["run"]["fps"],
                                                         index.entries[old]["run"]["fps"]))
        self.method_says(
            "The Compare tab applies the rule to all flights of a runner at once, so with no run ticked it can show "
            "something else for the same build: when the runner's newest job holds only runs of this build that "
            "cannot be used, while another build flew well in it, Compare shows this build as not ranked and the "
            "Advanced tab takes the build's last job that has a valid flight.")
        with open(os.path.join(os.path.dirname(TESTS), "rbench", "advindex.py"), encoding="utf-8") as handle:
            self.assertNotIn("None when Compare would have no figure for it", handle.read(),
                             "what Bases.build says of itself is what it does")

    def test_a_build_that_started_a_new_game_in_the_newest_job_stands_on_its_runs_from_a_save(self):
        """The second corner. v1.1.0 flew from a save five weeks before and started a new game in the newest job,
        beside v1.0.0, which flew from a save there. Compare takes the newest job as a whole, and so the build's
        new-game run; the base build is the build's flight from a save, which comes before one that started a new
        game. The method page says so."""
        runs = self.copy(A1, A2, B2)
        edit_json(os.path.join(runs, B2, "run.json"), lambda run: run.update(save={"start": "new_game"}))
        old = self.older_flight(runs, B2)
        index = self.index()
        index.refresh()
        self.assertEqual({run_id: index.entries[run_id]["run"]["start"] for run_id in (old, B2)},
                         {old: runners.START_SAVE, B2: runners.START_NEW_GAME})
        self.assertIn(index.entries[B2]["run"]["verdict"], advindex.VALID)
        picked = report.latest_repeats(report.list_runs(runs))
        self.assertEqual(sorted(picked), [A1, A2, B2])
        shown = report.compare_data([os.path.join(runs, run_id) for run_id in picked])
        build = next(item for item in shown["builds"] if item["build"] == self.V110["build"])
        self.assertEqual((build["n_used"], build["runs"]), (1, [B2]))
        changes, base = self.changes(index, base=self.V110)
        self.assertEqual((base["kind"], base["runs"]), ("build", 1))
        self.assertEqual((changes[old]["fps_pct"], changes[old]["word"]), (0.0, "within the noise"))
        self.assertEqual(changes[B2]["fps_pct"], percent(index.entries[B2]["run"]["fps"],
                                                         index.entries[old]["run"]["fps"]))
        self.assertEqual(changes[B2]["word"], "faster")
        self.method_says(
            "And when a build flew from a save in an older job and started a new game in the newest job, beside "
            "another build that flew from a save there, Compare takes its new-game runs and the Advanced tab its "
            "runs from a save.")

    def test_a_timed_run_stands_against_a_run_that_is_chosen(self):
        """A timed run records a scene somebody played. It is in no build's flights and has no run before it (the
        design's rule); its row says so, where a flight's row says that there is nothing to set it against."""
        timed = "A timed run is not set against the run or the build before it: choose a run as the base."
        scene = [variant(self.entries[A1], "t%d" % day, "2026-12-0%dT09:00:00Z" % day, mode="timed", scene="Beach",
                         build="attached")
                 for day in (1, 2)]
        index = self.held(list(self.entries.values()) + scene)
        for kind in ("previous", "build_before"):
            changes, _base = self.changes(index, base={"kind": kind})
            for key in ("t1", "t2"):
                self.assertEqual(changes[key], {"fps_pct": None, "p50_pct": None, "low_pct": None, "word": None,
                                                "marked": True, "why": [timed], "against": None})
            self.assertEqual(changes[A1]["why"], [NOTHING])
        # Timed runs count in no build: the flights of v1.0.0 are its two flights, whatever timed runs say.
        mixed = self.held(list(self.entries.values()) + [
            variant(self.entries[A1], "t3", "2026-12-01T08:00:00Z", mode="timed", scene="Beach", fps=10.0)])
        changes, base = self.changes(mixed, base={"kind": "build", "runner": "alder", "build": "rel-v1.0.0-0a0a0a0a"})
        self.assertEqual(base, self.v100())
        changes, _base = self.changes(mixed, base={"kind": "previous"})
        self.assertEqual((changes[A1]["against"], changes[A2]["against"]["id"]), (None, A1),
                         "a timed run is no run before a flight")
        # Against a run that is chosen a timed run has its change like any row.
        changes, _base = self.changes(index, base={"kind": "run", "id": "t1"})
        self.assertEqual((changes["t2"]["fps_pct"], changes["t2"]["word"], changes["t2"]["against"]["id"]),
                         (0.0, "within the noise", "t1"))

    def test_the_largest_set_of_equal_conditions_is_the_build(self):
        """Of sets of one size the one flown first; a flight Compare would not rank with that set is left out."""
        other = list(self.entries[B3]["cond"])
        entries = [variant(self.entries[A1], "r1", "2026-12-01T00:00:00Z", fps=50.0, build="rel-x"),
                   dict(variant(self.entries[A1], "r2", "2026-12-02T00:00:00Z", fps=80.0, build="rel-x"), cond=other),
                   variant(self.entries[A1], "r3", "2026-12-03T00:00:00Z", fps=60.0, build="rel-y")]
        index = self.held(entries)
        changes, base = self.changes(index, base={"kind": "build", "runner": "alder", "build": "rel-x"})
        self.assertEqual((base["runs"], changes["r3"]["fps_pct"], changes["r3"]["why"]), (1, 20.0, []))
        self.assertEqual(changes["r2"]["why"], [PRESET_DIFFERS])
        # Two against one: the larger set, whenever it was flown.
        entries.append(dict(variant(self.entries[A1], "r4", "2026-12-04T00:00:00Z", fps=100.0, build="rel-x"),
                            cond=other))
        changes, base = self.changes(self.held(entries), base={"kind": "build", "runner": "alder", "build": "rel-x"})
        self.assertEqual((base["runs"], changes["r3"]["fps_pct"], changes["r3"]["why"]), (2, percent(60.0, 90.0),
                                                                                         [PRESET_DIFFERS]))

    def test_the_spread_of_a_builds_repeats_is_its_noise(self):
        entries = [variant(self.entries[A1], "r1", "2026-12-01T00:00:00Z", fps=100.0, p50_ms=10.0, build="rel-x"),
                   variant(self.entries[A1], "r2", "2026-12-02T00:00:00Z", fps=110.0, p50_ms=9.0, build="rel-x"),
                   variant(self.entries[A1], "r3", "2026-12-03T00:00:00Z", fps=112.0, p50_ms=8.8, build="rel-y")]
        index = self.held(entries)
        changes, _base = self.changes(index, base={"kind": "build", "runner": "alder", "build": "rel-x"})
        self.assertEqual((changes["r3"]["fps_pct"], changes["r3"]["word"]), (percent(112.0, 105.0), "within the noise"))
        # Against one flight of that build the same row is clearly faster.
        changes, _base = self.changes(index, base={"kind": "run", "id": "r1"})
        self.assertEqual((changes["r3"]["fps_pct"], changes["r3"]["word"]), (12.0, "faster"))

    def test_the_run_before_and_the_build_before(self):
        changes, base = self.changes(base={"kind": "previous"})
        self.assertEqual(base, {"kind": "previous"})
        self.assertEqual({key: (change["against"] or {}).get("id") for key, change in changes.items()},
                         {A1: None, A2: A1, B1: None, B2: B1, B3: B2, S1: None})
        nothing = {"fps_pct": None, "p50_pct": None, "low_pct": None, "word": None, "marked": True, "why": [NOTHING],
                   "against": None}
        self.assertEqual([changes[run_id] for run_id in (A1, B1, S1)], [nothing] * 3)
        self.assertEqual((changes[A2]["word"], changes[A2]["why"], changes[A2]["against"]["kind"]),
                         ("within the noise", [], "run"))
        self.assertEqual(changes[B2]["why"], ["The base run is invalid: Compare would leave it out."])
        self.assertEqual(changes[B3]["why"], [PRESET_DIFFERS])
        changes, base = self.changes(base={"kind": "build_before"})
        self.assertEqual(base, {"kind": "build_before"})
        before = self.v100()
        self.assertEqual({key: change["against"] for key, change in changes.items()},
                         {A1: None, A2: None, S1: None, B1: before, B2: before, B3: before})
        self.assertEqual([changes[run_id] for run_id in (A1, A2, S1)], [nothing] * 3)
        self.assertEqual([(changes[run_id]["word"], changes[run_id]["why"]) for run_id in (B1, B2, B3)],
                         [("faster", [INVALID]), ("faster", []), ("faster", [PRESET_DIFFERS])])
        # The build before is the one first flown the latest before this build was: not the oldest of all.
        third = self.held(list(self.entries.values()) + [
            variant(self.entries[B2], "20261204T100000Z-alder-a", "2026-12-04T10:00:00Z", build="rel-v1.2.0",
                    build_label="v1.2.0")])
        changes, _base = self.changes(third, base={"kind": "build_before"})
        self.assertEqual((changes["20261204T100000Z-alder-a"]["against"]["build"],
                          changes["20261204T100000Z-alder-a"]["against"]["runs"]), ("rel-v1.1.0-1a1a1a1a", 1))

    def test_the_build_before_has_a_valid_flight(self):
        """Between the first flights of v1.0.0 and v1.1.0 stand a run that recorded no build and a build whose only
        flight is invalid. Neither can be stood against: the rows of v1.1.0 keep the build with valid flights."""
        nameless = variant(self.entries[A1], "20261203T100300Z-alder-a", "2026-12-03T10:03:00Z",
                           build=advindex.NO_BUILD, build_label="build not recorded")
        failed = variant(self.entries[A1], "20261203T100600Z-alder-a", "2026-12-03T10:06:00Z", build="rel-v1.0.5",
                         build_label="v1.0.5", verdict="invalid")
        before = self.v100()
        for between in ([nameless], [failed], [nameless, failed]):
            with self.subTest(between=[entry["id"] for entry in between]):
                changes, _base = self.changes(self.held(list(self.entries.values()) + between),
                                              base={"kind": "build_before"})
                self.assertEqual([changes[key]["against"] for key in (B1, B2, B3)], [before] * 3)
                self.assertEqual([changes[key]["word"] for key in (B1, B2, B3)], ["faster"] * 3)
                for entry in between:           # they stand against v1.0.0 themselves
                    self.assertEqual(changes[entry["id"]]["against"], before)
        # When no earlier build has a valid flight there is nothing to set against, as before.
        invalid = [variant(self.entries[run_id], run_id, verdict="invalid") for run_id in (A1, A2)]
        others = [self.entries[run_id] for run_id in (B1, B2, B3, S1)]
        changes, _base = self.changes(self.held(invalid + others + [nameless]), base={"kind": "build_before"})
        self.assertEqual({changes[key]["against"] for key in (B1, B2, B3)}, {None})
        self.assertEqual(changes[B2]["why"], [NOTHING])

    def test_an_invalid_run_is_marked(self):
        changes, _base = self.changes(base={"kind": "run", "id": B1})
        self.assertEqual(changes[B1]["why"], [], "the base's own row says nothing of itself")
        self.assertEqual(changes[A1]["why"], ["The base run is invalid: Compare would leave it out."])
        self.assertEqual(changes[B3]["why"], [PRESET_DIFFERS, "The base run is invalid: Compare would leave it out."])
        self.assertTrue(all(change["marked"] for key, change in changes.items() if key != B1))
        unchecked = self.held([self.entries[A1], variant(self.entries[A2], A2, verdict="not_checked")])
        changes, _base = self.changes(unchecked, base={"kind": "run", "id": A1})
        self.assertEqual((changes[A2]["why"], changes[A2]["marked"], changes[A2]["word"]),
                         (["This run is not checked: Compare would leave it out."], True, "within the noise"))
        # A run that did not get to its end says that, as its badge does, whichever side it stands on.
        for status, words in (("failed", "failed"), ("aborted", "was aborted"), (advindex.DID_NOT_END, "did not end"),
                              ("incomplete", "is invalid"), ("complete", "is invalid"), (None, "is invalid")):
            ended = self.held([self.entries[A1], variant(self.entries[A2], A2, verdict="invalid", status=status)])
            changes, _base = self.changes(ended, base={"kind": "run", "id": A1})
            self.assertEqual(changes[A2]["why"], ["This run %s: Compare would leave it out." % words])
            changes, _base = self.changes(ended, base={"kind": "run", "id": A2})
            self.assertEqual(changes[A1]["why"], ["The base run %s: Compare would leave it out." % words])
        # A run without figures has no change, and says why it would not count.
        failed = self.held([self.entries[A1], variant(self.entries[A2], A2, verdict="invalid", fps=None, p50_ms=None,
                                                      low_1pct_fps=None)])
        changes, _base = self.changes(failed, base={"kind": "run", "id": A1})
        self.assertEqual(changes[A2], dict(changes[A2], fps_pct=None, p50_pct=None, low_pct=None, word=None,
                                           marked=True, why=[INVALID]))

    def test_the_base_did_not_fly_the_zone(self):
        one_zone = variant(self.entries[A1], A1)
        del one_zone["zones"][1]
        index = self.held([one_zone, self.entries[B2]])
        zones, _base = self.changes(index, rows="zones", base={"kind": "run", "id": A1})
        self.assertEqual(zones[B2 + "#4"], dict(zones[B2 + "#4"], fps_pct=None, p50_pct=None, low_pct=None, word=None,
                                                marked=True, why=["The base did not fly zone 2."]))
        self.assertEqual((zones[B2 + "#3"]["word"], zones[B2 + "#3"]["why"]), ("faster", []))
        self.assertEqual(advindex.against_base(one_zone, self.entries[B2], 2),
                         {"marked": True, "why": ["The base did not fly zone 2."]})

    def test_a_zone_held_by_the_frame_rate_limit(self):
        capped = "The game's 60 fps limit shaped part of this flight: Compare would call no lead."
        self.copy(A1, B2)
        edit_json(os.path.join(self.runs, B2, "checks.json"), lambda checks: checks["checks"].append(
            {"id": "cap.frame_interval_share", "scope": "pass:4", "status": "warn", "expected": "under 10 %",
             "observed": "36 %", "evidence": "constructed"}))
        index = self.index()
        index.refresh()
        self.assertEqual([zone["capped"] for zone in index.entries[B2]["zones"]], [False, True])
        runs, _base = self.changes(index, base={"kind": "run", "id": A1})
        self.assertEqual((runs[B2]["why"], runs[B2]["marked"], runs[B2]["word"]), ([capped], True, "faster"))
        zones, _base = self.changes(index, rows="zones", base={"kind": "run", "id": A1})
        self.assertEqual([zones[B2 + "#%d" % number]["why"] for number in (3, 4)], [[], [capped]])
        # The base's zone counts as the row's does, and a build is capped where any flight of its set is.
        zones, _base = self.changes(index, rows="zones", base={"kind": "run", "id": B2})
        self.assertEqual([zones[A1 + "#%d" % number]["why"] for number in (3, 4)], [[], [capped]])
        runs, _base = self.changes(index, base={"kind": "build", "runner": "alder", "build": "rel-v1.1.0-1a1a1a1a"})
        self.assertEqual(runs[A1]["why"], [capped])

    def test_a_base_that_waits_for_its_entry(self):
        """While runs are still to be read, a base that is there is not called missing: the page asks again until
        the list is whole, and an answer that says "not found" would end that."""
        self.copy(A1, A2, B2)
        index = self.index()
        index.refresh(budget_s=0)
        self.assertEqual((list(index.entries), index.pending), ([B2], [A2, A1]))
        made = self.counted()
        answer = advindex.query(index, {"base": {"kind": "run", "id": A1}})
        self.assertEqual((made.call_count, list(index.entries)), (1, [B2]), "made for this answer, and not stored")
        self.assertEqual((answer["base"]["id"], answer["index"]["building"]), (A1, True))
        self.assertEqual([(row["run"], row["change"]["word"], row["change"]["against"]["id"])
                          for row in answer["data"]], [(B2, "faster", A1)])
        build = {"kind": "build", "runner": "alder", "build": "rel-v1.0.0-0a0a0a0a"}
        answer = advindex.query(index, {"base": build})
        self.assertEqual(answer["base"], dict(build, build_label=None, runs=0, spread_fps_pct=None,
                                              spread_p50_pct=None), "nothing is known of it yet")
        self.assertEqual([row["change"] for row in answer["data"]], [
            {"fps_pct": None, "p50_pct": None, "low_pct": None, "word": None, "marked": True, "why": [NOTHING],
             "against": None}])
        for missing in ("20991231T000000Z-none-a", "..", os.path.join("..", "runs", A1), 7):
            with self.assertRaises(advindex.NotFound):
                advindex.query(index, {"base": {"kind": "run", "id": missing}})
        # When every run is read the build has its flights, and a build without one is said to have none.
        index.refresh()
        answer = advindex.query(index, {"base": build})
        self.assertEqual((answer["base"]["runs"], answer["index"]["building"], made.call_count), (2, False, 3))
        with self.assertRaises(advindex.NotFound):
            advindex.query(index, {"base": dict(build, build="rel-v9")})

    def test_a_run_of_another_preset_is_marked_on_the_overlay(self):
        base, same, other, invalid = (self.entries[run_id] for run_id in (A1, B2, B3, B1))
        self.assertEqual(advindex.against_base(base, other, 2), {"marked": True, "why": [PRESET_DIFFERS]})
        self.assertEqual(advindex.against_base(base, same, 2), {"marked": False, "why": []})
        self.assertEqual(advindex.against_base(base, invalid, 1), {"marked": True, "why": [INVALID]})
        self.assertEqual(advindex.against_base(invalid, other), {"marked": True, "why": [
            PRESET_DIFFERS, "The base run is invalid: Compare would leave it out."]})
        self.assertEqual(advindex.against_base(base, base, 2), {"marked": False, "why": []})
        self.assertEqual(advindex.against_base({}, {}), {"marked": False, "why": []})
        # They are the sentences the table's change carries for the same pair.
        zones, _base = self.changes(rows="zones", base={"kind": "run", "id": A1})
        for run_id in ALL:
            self.assertEqual(advindex.against_base(base, self.entries[run_id], 2)["why"], zones[run_id + "#4"]["why"])
        # An entry made for one request and not stored says the same.
        peeked = self.index(os.path.join(self.work, "no-runs")).peek(B3, os.path.join(self.made, B3))
        self.assertEqual(advindex.against_base(base, peeked, 2), {"marked": True, "why": [PRESET_DIFFERS]})


class Cost(Runs):
    """What must not grow with the number of runs is counted."""

    def many(self, count, **cells):
        first, second = (advindex.entry_of(os.path.join(self.made, run_id)) for run_id in (A1, B2))
        return [variant((first, second)[number % 2], "r%05d" % number,
                        "2026-%02d-%02dT00:00:00Z" % (1 + number // 28 % 12, 1 + number % 28), **cells)
                for number in range(count)]

    def test_a_table_of_many_rows_is_quick(self):
        index = self.held(self.many(500))
        request = {"rows": "zones", "sort": [{"key": "fps", "dir": "desc"}], "limit": 50, "base": {"kind": "previous"},
                   "filters": [{"key": "fps", "op": "ge", "value": 1}, {"key": "runner", "op": "is", "value": "alder"}]}
        with mock.patch.object(advindex, "change_of", wraps=advindex.change_of) as change_of:
            answer = advindex.query(index, request)
            self.assertEqual((answer["total"], answer["matched"], len(answer["data"])), (1000, 1000, 50))
            self.assertEqual(change_of.call_count, 50, "a change is worked out for the rows that are shown")
            fps = [row["cells"][6] for row in answer["data"]]
            self.assertEqual(fps, sorted(fps, reverse=True))
            # Sorting by the change needs every row's change, once.
            advindex.query(index, dict(request, sort=[{"key": "change_fps_pct", "dir": "asc"}]))
            self.assertEqual(change_of.call_count, 50 + 1000)

    def test_a_build_of_many_flights_is_quick(self):
        """One build with 2,000 flights: its medians are worked out once for a query, and its flights' conditions
        are compared set by set, never flight by flight."""
        newer = variant(advindex.entry_of(os.path.join(self.made, B2)), "newer", "2027-06-01T00:00:00Z",
                        build="rel-two")
        index = self.held(self.many(2000, build="rel-one") + [newer])
        advindex._pair_words.clear()
        with mock.patch.object(report, "pair_words", wraps=report.pair_words) as pair_words, \
                mock.patch.object(advindex.Bases, "build", autospec=True, side_effect=advindex.Bases.build) as build:
            answer = advindex.query(index, {"base": {"kind": "build", "runner": "alder", "build": "rel-one"},
                                            "limit": 1000})
            self.assertEqual((answer["base"]["runs"], answer["matched"], len(answer["data"])), (2000, 2001, 1000))
            self.assertLessEqual(pair_words.call_count, 4, "two sets of conditions, in both directions at most")
            self.assertEqual(build.call_count, 1)
            before = advindex.query(index, {"base": {"kind": "build_before"}, "limit": 1000,
                                            "sort": [{"key": "change_fps_pct", "dir": "desc"}]})
            against = before["data"][0]["change"]["against"]
            self.assertEqual({name: against[name] for name in ("kind", "runner", "build", "runs")},
                             {"kind": "build", "runner": "alder", "build": "rel-one", "runs": 2000})
            self.assertLessEqual(pair_words.call_count, 4)


class RunView(Runs):
    """One run for the chart."""

    KEYS = ["build_label", "created_utc", "frames_problem", "frames_state", "label", "memory", "mode", "passes",
            "practice_speed", "run", "runner", "runner_name", "scene", "schema", "start", "status", "verdict"]

    def view(self, index, run_id, header=None, runs=None):
        return advindex.run_view(index, run_id, os.path.join(runs or self.made, run_id), header)

    def test_run_view_without_and_with_a_cache_head(self):
        index = self.index(self.made)
        made = self.counted()
        plain = self.view(index, B1)
        self.assertEqual((made.call_count, index.entries), (1, {}), "the list of runs is not waited for, nor added to")
        self.assertEqual(sorted(plain), self.KEYS)
        self.assertEqual({name: plain[name] for name in self.KEYS if name not in ("passes", "start", "memory")},
                         {"schema": "rbench-advanced-run-1", "run": B1, "status": "complete", "verdict": "invalid",
                          "mode": "route", "scene": None, "runner": "alder", "runner_name": "alder",
                          "build_label": "v1.1.0 (release, exe 1a1a1a1a)",
                          "label": "constructed", "created_utc": "2026-12-03T10:10:00Z", "frames_state": "not_read",
                          "frames_problem": None, "practice_speed": None})
        results = load_json(os.path.join(self.made, B1, "results.json"))
        self.assertEqual([(one["pass"], one["zone"], one["name"], one["measured"], one["planned_s"], one["complete"],
                           one["reason"]) for one in plain["passes"]],
                         [(1, 1, "island-road", False, 6, True, None), (2, 2, "downtown", False, 6, True, None),
                          (3, 1, "island-road", True, 6, True, None), (4, 2, "downtown", True, 6, True, None)])
        self.assertEqual([one["duration_s"] for one in plain["passes"]], [6.04] * 4)
        self.assertEqual([one["since_start_s"] for one in plain["passes"]], [5.598, 13.239, 20.88, 28.521])
        # The frame rate and the count of frames of a measured pass are the analysis's; the rest needs the frames.
        self.assertEqual([(one["fps"], one["frames"]) for one in plain["passes"]], [(None, None), (None, None)] + [
            (zone["fps_mean"], zone["samples"]) for zone in results["zones"]])
        for one in plain["passes"]:
            self.assertEqual(sorted(one), ["complete", "duration_s", "fps", "frames", "measured", "median_ms", "name",
                                           "pass", "planned_s", "reason", "since_start_s", "stutter_over_ms",
                                           "stutters", "worst", "zone"])
            self.assertEqual((one["median_ms"], one["stutters"], one["stutter_over_ms"], one["worst"]),
                             (None, None, None, None))
        self.assertEqual(plain["start"], [
            {"step": "capture_started", "text": "the frame capture started", "at_s": -0.002, "took_s": None},
            {"step": "runner_started", "text": "the game was started", "at_s": 0.0, "took_s": 0.002},
            {"step": "hook_ready", "text": "the flight code was ready", "at_s": 1.998, "took_s": 1.998},
            {"step": "first_event", "text": "the game was in the world", "at_s": 3.998, "took_s": 2.0},
            {"step": "first_flight", "text": "the first flight began", "at_s": 5.598, "took_s": 1.6},
            {"step": "finished", "text": "the last flight was over", "at_s": 34.568, "took_s": 28.97},
            {"step": "runner_exited", "text": "the game had closed", "at_s": 35.068, "took_s": 0.5}])
        self.assertEqual(plain["memory"], {"looks": 14, "peaks": {"vram_mb": 7810.0, "ram_mb": 9610.0,
                                                                  "card_mb": 12288.0, "card_used_mb": 8870.0}})
        header = advcache.frames_from(os.path.join(self.made, B1)).header
        read = self.view(index, B1, header)
        self.assertEqual({name: read[name] for name in self.KEYS if name not in ("passes", "frames_state")},
                         {name: plain[name] for name in self.KEYS if name not in ("passes", "frames_state")})
        self.assertEqual(read["frames_state"], "ready")
        heads = {one["pass"]: one for one in header["passes"]}
        for one, before in zip(read["passes"], plain["passes"]):
            head = heads[one["pass"]]
            self.assertEqual((one["frames"], one["median_ms"], one["stutters"], one["stutter_over_ms"], one["worst"]),
                             (head["frames"], round(head["median_ms"], 3), head["stutters"],
                              round(head["stutter_over_ms"], 3), head["worst"]))
            self.assertEqual({name: one[name] for name in ("pass", "zone", "fps", "duration_s", "since_start_s")},
                             {name: before[name] for name in ("pass", "zone", "fps", "duration_s", "since_start_s")})
        self.assertEqual([one["stutters"] for one in read["passes"]], [0, 0, 1, 3])
        self.assertEqual((len(read["passes"][3]["worst"]), read["passes"][3]["worst"][0]), (10, [2.361, 175.0]))
        json.dumps(read)

    def test_the_state_of_a_runs_frames(self):
        self.copy(A1, B1, A2, B2)
        header = self.keep_frames(B1)
        os.remove(os.path.join(self.runs, A2, "presentmon-frames.csv"))
        edit_json(os.path.join(self.runs, B2, "run.json"), lambda record: record.update(status="running"))
        self.live_lock(B2)
        index = self.index()
        index.refresh()
        self.assertEqual([self.view(index, run_id, runs=self.runs)["frames_state"] for run_id in (A1, A2, B2)],
                         ["not_read", "none", "live"])
        self.assertEqual(self.view(index, B1, header, self.runs)["frames_state"], "ready")
        # The figures are known, but the frames themselves are no longer kept: the chart would have to read them.
        self.assertEqual(advindex.frames_state(index.entries[B1]), "ready")
        self.assertEqual(self.view(index, B1, None, self.runs)["frames_state"], "not_read")
        self.assertEqual(self.view(index, A1, runs=self.runs)["memory"]["looks"], 0)
        # A frame file that cannot be used says so with the reader's own sentence.
        broken = dict(header, usable=False, problems=["the stamps of the frame file are not in order"],
                      passes=[{key: one[key] for key in ("pass", "zone", "name", "measured", "seconds", "start_qpc",
                                                         "end_qpc", "checkpoints_qpc")} for one in header["passes"]])
        view = self.view(index, B1, broken, self.runs)
        self.assertEqual((view["frames_state"], view["frames_problem"]),
                         ("ready", "the stamps of the frame file are not in order"))
        self.assertEqual([(one["median_ms"], one["worst"]) for one in view["passes"]], [(None, None)] * 4)
        self.assertEqual([one["frames"] for one in view["passes"]][:2], [None, None])

    def test_a_run_that_was_never_analysed(self):
        index = self.index(os.path.dirname(SERIES_RUN))
        view = self.view(index, os.path.basename(SERIES_RUN), runs=os.path.dirname(SERIES_RUN))
        self.assertEqual((view["status"], view["verdict"], view["frames_state"], view["memory"]),
                         ("complete", "invalid", "not_read", {"looks": 0, "peaks": None}))
        self.assertEqual([(one["pass"], one["zone"], one["measured"], one["complete"], one["fps"], one["frames"])
                          for one in view["passes"]], [(1, 1, True, True, None, None), (2, 2, True, True, None, None)])
        # Its record holds no time of the start: the steps are there, none with a time.
        self.assertEqual([(step["step"], step["at_s"], step["took_s"]) for step in view["start"]],
                         [(name, None, None) for name, _text in advindex.START_STEPS])
        self.assertEqual(len(view["start"]), 7)

    def test_a_timed_run_is_a_recording_and_no_flight(self):
        """A timed run records a game somebody started and played: rbench started no game, there is no flight code,
        no world to reach and no flight. Its answer says what kind of run it is and which scene was played, and its
        start holds the steps a recording has, counted from the start of the frame capture."""
        self.copy(A1, B1)

        def timed(record):
            record.update(mode="timed", timed={"scene": "Beach", "seconds": 6, "countdown": 5,
                                               "started_by": "rbench did not start the program: it was already "
                                                             "running"})
            stamps = record["timeline_qpc"]
            stamps["runner_started"] = stamps["capture_started"]        # as a timed run writes it
        edit_json(os.path.join(self.runs, A1, "run.json"), timed)
        index = self.index()
        index.refresh()
        view = self.view(index, A1, runs=self.runs)
        self.assertEqual(sorted(view), self.KEYS)
        self.assertEqual((view["mode"], view["scene"]), ("timed", "Beach"))
        self.assertEqual([(step["step"], step["text"]) for step in view["start"]],
                         [("capture_started", "the frame capture started"), ("first_event", "the countdown began"),
                          ("first_flight", "the recording began"), ("finished", "the recording ended")])
        self.assertEqual([step["at_s"] for step in view["start"]][:2], [0.0, 4.0])
        self.assertEqual([step["took_s"] for step in view["start"]][:2], [None, 4.0])
        said = " ".join(step["text"] for step in view["start"])
        for word in ("game was started", "flight", "world", "closed"):
            self.assertNotIn(word, said)
        # The table's rows say it too: a timed run's one part is the scene, no zone of the route.
        rows = advindex.query(index, {"rows": "zones", "columns": ["zone", "zone_name"]})["data"]
        self.assertEqual({(row["run"], row["mode"], row["scene"]) for row in rows},
                         {(A1, "timed", "Beach"), (B1, "route", None)})
        runs = advindex.query(index, {"rows": "runs", "columns": ["mode"]})["data"]
        self.assertEqual([(row["run"], row["mode"], row["scene"], row["cells"]) for row in runs],
                         [(B1, "route", None, ["route"]), (A1, "timed", "Beach", ["timed"])])
        # A flight of the route is told as before, word for word.
        route = self.view(index, B1, runs=self.runs)
        self.assertEqual((route["mode"], route["scene"]), ("route", None))
        self.assertEqual([(step["step"], step["text"]) for step in route["start"]], list(advindex.START_STEPS))
        # An entry kept from before the scene was told still names it, from the one part a timed run has.
        old = variant(index.entries[A1], "t1", zone_cells={"zone_name": "Harbour"})
        del old["run"]["scene"]
        self.assertEqual(advindex.query(self.held([old]), {})["data"][0]["scene"], "Harbour")

    def test_a_step_that_was_not_reached(self):
        self.copy(B1)
        edit_json(os.path.join(self.runs, B1, "run.json"), lambda record: (
            record["timeline_qpc"].update(hook_ready=0, runner_exited=0), record.update(fake={"speed": 4.0})))
        view = self.view(self.index(), B1, runs=self.runs)
        self.assertEqual([(step["step"], step["at_s"], step["took_s"]) for step in view["start"]][2:4],
                         [("hook_ready", None, None), ("first_event", 3.998, 3.998)])
        self.assertEqual(view["start"][-1], {"step": "runner_exited", "text": "the game had closed", "at_s": None,
                                             "took_s": None})
        self.assertEqual(view["practice_speed"], 4.0)


if __name__ == "__main__":
    unittest.main()
