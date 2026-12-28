# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""rbench.export: run and comparison exports, "Copy diagnostics", and the scan that nothing private leaves
(WP-R acceptance 6). Every value that must not leave is constructed here: the placeholder account "someone" on a
PC "BENCH-PC-07", folders below a temporary folder, a game-file hash and a profile container id."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.dont_write_bytecode = True

import csv
import io
import json
import re
import shutil
import tempfile
import unittest
from unittest import mock

from rbench import export, report  # noqa: E402

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "compare")
USER, MACHINE = "someone", "BENCH-PC-07"
HOME = "C:\\Users\\someone"
GAME_SHA = "9f" * 32
CONTAINER_ID = "c0ffee0000000042"
CONTAINER = ("saves/0009000000000001/00000000-0000-0000-0000-00007952987a/SettingsProfileSettings~%s" % CONTAINER_ID)
ABSOLUTE = re.compile(r"(?i)(?<![\w])[a-z]:[\\/]")
UNC = re.compile(r"(?<![\w>\\])\\\\[\w.$-]+\\")
HEX64 = re.compile(r"[0-9a-fA-F]{64}")
REAL_NAMES = [value for value in (os.environ.get("USERNAME"), os.environ.get("COMPUTERNAME")) if value and len(value) >= 6]


def strings(value):
    """Every string of a JSON value, keys included."""
    if isinstance(value, dict):
        return [item for key, inner in value.items() for item in [str(key)] + strings(inner)]
    if isinstance(value, list):
        return [item for inner in value for item in strings(inner)]
    return [value] if isinstance(value, str) else []


def leaks(text):
    """What identifies the user, the PC or the player's files in an exported text (JSON is read as its strings)."""
    try:
        text = "\n".join(strings(json.loads(text)))
    except ValueError:
        pass
    found = ["absolute path %r" % text[m.start():m.start() + 40] for m in ABSOLUTE.finditer(text)]
    found += ["share %r" % text[m.start():m.start() + 40] for m in UNC.finditer(text)]
    found += ["full hash %s" % m.group(0)[:12] for m in HEX64.finditer(text)]
    for name in [USER, MACHINE, GAME_SHA[:12], CONTAINER_ID, "00007952987a"] + REAL_NAMES:
        if name.lower() in text.lower():
            found.append("name %r" % name)
    return found


class Exports(unittest.TestCase):

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="rbench-export-")
        self.addCleanup(shutil.rmtree, self.root, True)
        self.data_root = os.path.join(self.root, "data")
        environ = {"USERNAME": USER, "COMPUTERNAME": MACHINE, "USERDOMAIN": MACHINE,
                   "USERPROFILE": HOME, "RBENCH_DATA_ROOT": self.data_root}
        patcher = mock.patch.dict(os.environ, environ)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.out = os.path.join(self.root, "out")
        os.makedirs(self.out)

    def copy(self, group):
        """The runs of a fixture group, copied, each given what must not leave the PC."""
        target = os.path.join(self.root, "runs", group)
        shutil.copytree(os.path.join(FIXTURES, group), target)
        folders = [os.path.join(target, name) for name in sorted(os.listdir(target))]
        for folder in folders:
            path = os.path.join(folder, "run.json")
            with open(path, encoding="utf-8") as handle:
                run = json.load(handle)
            run["runner"]["host_dir"] = os.path.join(self.root, "hosts", run["runner"]["name"])
            run["command"] = ["D:\\Games\\runners\\%s.exe" % run["runner"]["name"], "run",
                              HOME + "\\Games\\title\\default.xex"]
            run["env"] = {"LARP_DATA_DIR": os.path.join(folder, "data"), "LARP_CACHE_DIR": "\\\\nas01\\cache\\x"}
            run["label"] = "made on %s by %s" % (MACHINE, USER)
            run["vendor"] = {"game_sha256": GAME_SHA, "hook_sha256": "d0" * 32}
            run["profile_container"] = {"in_place": True, "container": CONTAINER, "files": 3,
                                        "name": "SettingsProfileSettings~%s" % CONTAINER_ID, "sha256": "c3" * 32}
            run["capture"]["exe"] = HOME + "\\tools\\PresentMon-2.6.1-x64.exe"
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(run, handle)
            path = os.path.join(folder, "checks.json")
            with open(path, encoding="utf-8") as handle:
                checks = json.load(handle)
            checks["checks"].append({"id": "conditions.data_dir", "scope": "run", "status": "pass",
                                     "expected": os.path.join(folder, "data"),
                                     "observed": "C:/Users/someone/AppData/Local/rbench/runs/x/data",
                                     "evidence": "settings %s\\data\\7952987A\\settings.ini: 14 of 116 options set; "
                                                 "%s" % (folder, CONTAINER)})
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(checks, handle)
        return folders

    def test_a_run_in_every_format(self):
        run_dir = self.copy("single")[0]
        name = os.path.basename(run_dir)
        for fmt in export.FORMATS:
            with self.subTest(fmt=fmt):
                path = export.export_run(run_dir, self.out, fmt)
                self.assertEqual(path, os.path.join(self.out, "%s.%s" % (name, fmt)))
                with open(path, encoding="utf-8") as handle:
                    text = handle.read()
                self.assertEqual(leaks(text), [])
                self.assertIn(name, text)
        with open(os.path.join(self.out, name + ".csv"), encoding="utf-8") as handle:
            rows = list(csv.reader(handle))
        with open(os.path.join(run_dir, "results.json"), encoding="utf-8") as handle:
            results = json.load(handle)
        self.assertEqual(rows[0][:4], ["run", "zone", "name", "seconds"])
        self.assertEqual(len(rows), 1 + len(results["zones"]) + 2)
        self.assertEqual(float(rows[1][rows[0].index("fps_mean")]), round(results["zones"][0]["fps_mean"], 4))
        self.assertEqual(rows[-1][1], "mean")
        with open(os.path.join(self.out, name + ".json"), encoding="utf-8") as handle:
            data = json.load(handle)
        self.assertEqual(data["schema"], "rbench-export-run-1")
        self.assertEqual(data["summary"]["id"], name)
        self.assertNotIn("profile_container", json.dumps(data["run"].get("profile_container", {})).replace(
            "profile_container", ""))
        self.assertEqual(sorted(data["run"]["profile_container"]), ["in_place", "sha256"])
        self.assertEqual(data["run"]["profile_container"]["sha256"], "c3" * 6)
        self.assertNotIn("host_dir", data["run"]["runner"])
        self.assertNotIn("command", data["run"])
        with open(os.path.join(self.out, name + ".md"), encoding="utf-8") as handle:
            self.assertTrue(handle.read().startswith("#"))

    def test_the_json_export_carries_the_memory_looks(self):
        run_dir = self.copy("single")[0]
        name = os.path.basename(run_dir)
        head = {"schema": "rbench-memory-1", "qpc_hz": 10000000, "every_s": 2.0, "card_mb": 12288.0,
                "columns": ["qpc", "vram_mb", "card_used_mb", "ram_mb", "private_mb", "took_ms"]}
        rows = [[502070891000, 7426.1, 8486.1, 9366.5, 12199.0, 2.3],
                [502050870000, 7412.1, 8472.1, 9358.3, 12189.6, 2.1],
                [502090912000, None, None, 9370.2, 12204.4, 1.9]]       # one where Windows gave no video memory
        with open(os.path.join(run_dir, "memory.jsonl"), "w", encoding="utf-8", newline="\n") as handle:
            handle.write("".join(json.dumps(line, separators=(",", ":")) + "\n" for line in [head] + rows))
            handle.write("[5021109")                                     # a last line that was cut off
        with open(export.export_run(run_dir, self.out, "json"), encoding="utf-8") as handle:
            text = handle.read()
        data = json.loads(text)
        self.assertEqual(data["memory_looks"], {"card_mb": 12288.0, "every_s": 2.0, "qpc_hz": 10000000,
                                                "rows": sorted(rows)})
        self.assertEqual(leaks(text), [])
        # Nothing else of the export moved, and the other two formats hold no reading.
        self.assertEqual(sorted(data), ["checks", "exported_by", "memory_looks", "results", "run", "schema", "summary"])
        self.assertEqual((data["schema"], data["summary"]["id"]), ("rbench-export-run-1", name))
        for fmt in ("md", "csv"):
            with open(export.export_run(run_dir, self.out, fmt), encoding="utf-8") as handle:
                other = handle.read()
            self.assertNotIn("memory_looks", other)
            self.assertNotIn("502070891000", other)

    def test_the_json_export_carries_null_for_an_old_run(self):
        run_dir = self.copy("single")[0]
        self.assertFalse(os.path.exists(os.path.join(run_dir, "memory.jsonl")), "the fixture is an old run")
        data = json.loads(export.run_export_text(run_dir, "json"))
        self.assertIn("memory_looks", data)
        self.assertIsNone(data["memory_looks"])
        # A file of that name with another head is no file of readings.
        with open(os.path.join(run_dir, "memory.jsonl"), "w", encoding="utf-8", newline="\n") as handle:
            handle.write('{"schema":"rbench-memory-9","columns":["qpc"]}\n[502050870000]\n')
        self.assertIsNone(json.loads(export.run_export_text(run_dir, "json"))["memory_looks"])

    def test_what_the_sanitizer_puts_in(self):
        run_dir = self.copy("single")[0]
        text = export.run_export_text(run_dir, "json")
        data = json.loads(text)
        evidence = [item for item in data["checks"]["checks"] if item["id"] == "conditions.data_dir"][-1]
        self.assertEqual(evidence["expected"], "<run>\\data")
        self.assertTrue(evidence["evidence"].startswith("settings <run>\\data\\7952987A\\settings.ini: 14 of 116"))
        self.assertIn("saves/<id>/<id>/SettingsProfileSettings~<id>", evidence["evidence"])
        self.assertEqual(evidence["observed"], "<home>/AppData/Local/rbench/runs/x/data")
        self.assertEqual(data["run"]["label"], "made on <machine> by <user>")
        self.assertEqual(data["run"]["capture"]["exe"], "<home>\\tools\\PresentMon-2.6.1-x64.exe")

    def test_a_comparison_in_every_format(self):
        folders = self.copy("repeats")
        expected = report.compare_data(folders)["lead"]["text"]
        for fmt in export.FORMATS:
            with self.subTest(fmt=fmt):
                path = export.export_compare(folders, self.out, fmt)
                self.assertEqual(path, os.path.join(self.out, "comparison.%s" % fmt))
                with open(path, encoding="utf-8") as handle:
                    text = handle.read()
                self.assertEqual(leaks(text), [])
                self.assertIn(expected, text)
        with open(os.path.join(self.out, "comparison.csv"), encoding="utf-8") as handle:
            rows = list(csv.reader(handle))
        self.assertEqual([row[0] for row in rows[1:]], ["build"] * 2 + ["run"] * 6 + ["lead"])
        self.assertEqual(rows[1][1], "1")
        with open(os.path.join(self.out, "comparison.json"), encoding="utf-8") as handle:
            data = json.load(handle)
        self.assertEqual((data["schema"], data["export_schema"]), ("rbench-compare-1", "rbench-export-compare-1"))
        self.assertEqual(data["lead"]["text"], expected)

    def test_include_invalid_reaches_the_export(self):
        folders = self.copy("repeats")
        plain = json.loads(export.compare_export_text(folders, "json"))
        wide = json.loads(export.compare_export_text(folders, "json", include_invalid=True))
        self.assertTrue(plain["excluded"])
        self.assertEqual(wide["excluded"], [])

    def test_the_destination(self):
        run_dir = self.copy("single")[0]
        path = os.path.join(self.out, "mine.txt")
        self.assertEqual(export.export_run(run_dir, path, "csv"), path)
        self.assertTrue(os.path.isfile(path))
        with self.assertRaises(ValueError):
            export.export_run(run_dir, self.out, "xlsx")
        with self.assertRaises(ValueError):
            export.export_run(run_dir, os.path.join(self.out, "missing", "x.md"), "md")
        self.assertFalse(os.path.exists(os.path.join(self.out, "missing")))


class SanitizerText(unittest.TestCase):

    def sanitizer(self, **environ):
        base = {"USERNAME": "pat-tester", "COMPUTERNAME": MACHINE, "USERPROFILE": HOME,
                "ProgramFiles": "C:\\Program Files", "RBENCH_DATA_ROOT": "C:\\rbench-data"}
        base.update(environ)
        return export.Sanitizer({"runs_dir": "C:\\rbench-data\\runs"}, base, ["C:\\rbench-data\\runs\\R1"])

    def test_known_folders_in_every_form(self):
        clean = self.sanitizer()
        self.assertEqual(clean.text("C:\\rbench-data\\runs\\R1\\run.json"), "<run>\\run.json")
        self.assertEqual(clean.text("c:/rbench-data/runs/R2/run.json"), "<runs>/R2/run.json")
        # In JSON text a backslash is doubled.
        self.assertEqual(clean.text(json.dumps("C:\\rbench-data\\logs")), json.dumps("<data>\\logs"))
        self.assertEqual(clean.text("C:\\Program Files\\PresentMon\\PresentMon.exe started"),
                         "<programfiles>\\PresentMon\\PresentMon.exe started")
        self.assertEqual(clean.text("C:\\Users\\SomeOne\\Desktop"), "<home>\\Desktop")

    def test_a_folder_of_main_saves_that_was_chosen(self):
        chosen = os.path.abspath(os.path.join(os.sep, "elsewhere", "play"))
        clean = export.Sanitizer({"play_dir": chosen}, {})
        self.assertEqual(clean.text(os.path.join(chosen, "alder", "runner.log")),
                         os.path.join("<play>", "alder", "runner.log"))

    def test_other_paths_names_and_hashes(self):
        clean = self.sanitizer()
        self.assertEqual(clean.text("read D:\\Games\\title\\game.exe and F:\\x"), "read <path>\\game.exe and <path>")
        self.assertEqual(clean.text("from \\\\nas01\\share\\file.csv"), "from <path>\\file.csv")
        self.assertEqual(clean.text("user pat-tester on bench-pc-07"), "user <user> on <machine>")
        self.assertEqual(clean.text("sha " + "ab" * 32), "sha " + "ab" * 6)
        self.assertEqual(clean.text("SettingsProfileSettings~" + CONTAINER_ID), "SettingsProfileSettings~<id>")
        self.assertEqual(clean.text("short ab12 and 3840x2160"), "short ab12 and 3840x2160")

    def test_data(self):
        clean = self.sanitizer()
        data = clean.data({"vendor": {"game_sha256": GAME_SHA, "game_exe_sha256": GAME_SHA, "hook_sha256": "d0" * 32},
                           "profile_container": {"container": CONTAINER, "name": "x", "files": 3, "in_place": True},
                           "list": [HOME + "\\a.txt", 3, None]})
        self.assertEqual(data, {"vendor": {"hook_sha256": "d0" * 6}, "profile_container": {"in_place": True},
                                "list": ["<home>\\a.txt", 3, None]})


class Diagnostics(unittest.TestCase):

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="rbench-diag-")
        self.addCleanup(shutil.rmtree, self.root, True)
        self.environ = {"USERNAME": USER, "COMPUTERNAME": MACHINE, "USERPROFILE": HOME,
                        "LOCALAPPDATA": HOME + "\\AppData\\Local",
                        "RBENCH_DATA_ROOT": os.path.join(self.root, "data")}
        self.cfg = {"schema": 2, "work_dir": os.path.join(self.root, "work"), "theme": "dark",
                    "runs_dir": os.path.join(self.root, "work", "runs"), "capture_backend": "broker",
                    "tools": {"install_dir": "D:\\elsewhere\\Tools", "mode": "auto"},
                    "advanced": {"debug": True}, "label": "", "game": {"exe": HOME + "\\x.exe"}}

    def probes(self):
        def broken():
            raise RuntimeError(HOME + "\\secret")
        return [("capture", lambda: {"backend": "broker", "ready": True, "sha256": "ab" * 32,
                                     "exe": HOME + "\\tools\\PresentMon.exe"}),
                ("hook pack", broken),
                ("note", lambda: "found on %s at D:\\Games\\title\\game.exe" % MACHINE)]

    def test_the_text(self):
        filler = ["2026-11-01T09:00:%02dZ INFO line %d" % (index % 60, index) for index in range(300)]
        log = filler + ["2026-11-01T09:10:00Z INFO run written to %s" % os.path.join(self.cfg["runs_dir"], "R1"),
                        "2026-11-01T09:10:01Z WARN %s on %s: %s" % (USER, MACHINE, CONTAINER),
                        "2026-11-01T09:10:02Z INFO hash %s from \\\\nas01\\share\\x.csv" % GAME_SHA]
        text = export.diagnostics(self.cfg, probes=self.probes(), environ=self.environ, log_lines=log)
        self.assertEqual(leaks(text), [])
        self.assertTrue(text.startswith("rbench diagnostics\n"))
        self.assertIn("  theme: \"dark\"", text)
        self.assertIn("  capture_backend: \"broker\"", text)
        self.assertIn("  tools.install_dir: <set>", text)
        self.assertIn("  tools.mode: <set>", text)
        self.assertIn("  advanced.debug: true", text)
        self.assertIn("  label: <not set>", text)
        self.assertIn("  game.exe: <set>", text)
        self.assertIn("  hook pack: could not be read (RuntimeError)", text)
        self.assertIn('"exe": "<home>\\\\tools\\\\PresentMon.exe"', text)
        self.assertIn('"sha256": "<sha256>"', text)
        self.assertIn("INFO hash <sha256> from <path>\\x.csv", text)
        self.assertIn("  note: found on <machine> at <path>\\game.exe", text)
        self.assertIn("run written to <runs>\\R1", text)
        self.assertIn("<user> on <machine>: saves/<id>/<id>/SettingsProfileSettings~<id>", text)
        tail = text.split("last 200 lines of app.log:\n", 1)[1].splitlines()
        self.assertEqual(len(tail), 200)
        self.assertNotIn("line 102", text)
        self.assertIn("line 103", text)

    def test_the_log_file(self):
        text = export.diagnostics(self.cfg, probes=[], environ=self.environ)
        self.assertIn("  (no log yet)", text)
        logs = os.path.join(self.cfg["work_dir"], "logs")
        os.makedirs(logs)
        with open(os.path.join(logs, "app.log"), "w", encoding="utf-8") as handle:
            handle.write("".join("line %d\n" % index for index in range(250)) + "saved to %s\n" % logs)
        text = export.diagnostics(self.cfg, probes=[], environ=self.environ)
        self.assertIn("  saved to <logs>", text)
        self.assertNotIn("line 50\n", text)
        self.assertIn("line 51\n", text)
        self.assertEqual(leaks(text), [])

    def test_the_default_probes_are_named_and_not_run_here(self):
        names = [name for name, _function in export._default_probes(self.cfg)]
        self.assertEqual(names, ["capture", "runtimes", "hook pack"])


if __name__ == "__main__":
    unittest.main()
