# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import json
import unittest

import core_support
from rbench import hosts, providers

SHVI_READY = """[22:22:35.366] ScriptHook VI core, ABI 1.10. Runner C:\\work\\hosts\\vodka-shvi\\vodka.exe; looking for the title on its command line
[22:22:35.991] ScriptHook VI core, ABI 1.10. Host game_scarlett_master.exe 0.0.0.0 (runner start)
[22:22:35.992] crash reports: not started: CreateProcess failed (2)
[22:22:35.992] overlay: off (shvi\\overlay.off)
[22:22:37.461] title: native table: 79 bound, 2 denied, 0 id mismatches, 0 outside the image
[22:22:37.500] plugin benchmark_flyover.asi: load returned 0
[22:22:37.513] ready: 1 plugin(s); scripts start after 30 offline ticks
[22:23:16.574] game-ready gate open: plugins run
[22:23:18.100] ready-check t=2 faded_in=1 gameplay_cam=0 playing=1 ped=1 pos=1.0,2.0,3.0 best_stable=0.00
"""


def write(path, data=b"x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(data if isinstance(data, bytes) else data.encode("utf-8"))


class HookStateTest(unittest.TestCase):
    def setUp(self):
        self.folder = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.folder)
        self.log = os.path.join(self.folder, "shvi.log")

    def state(self, text, provider="shvi"):
        write(self.log, text)
        return providers.hook_state(provider, self.log)

    def test_shvi(self):
        self.assertEqual(providers.hook_state("shvi", self.log), "waiting")
        self.assertEqual(self.state(SHVI_READY.split("[22:22:37.513]")[0]), "waiting")
        self.assertEqual(self.state(SHVI_READY), "ready")
        inert = self.state("title D:\\Games\\g.exe (build 1); waiting for the runner to map it\n"
                           "title not found in memory after 600 s; staying inert\n")
        self.assertTrue(inert.startswith("inert: "), inert)
        self.assertIn("staying inert", inert)
        none = self.state("plugin benchmark_flyover.asi: load failed (126)\nready: 0 plugin(s); nothing to run\n")
        self.assertTrue(none.startswith("inert: the hook loaded no plugin"), none)
        self.assertIn("load failed", none)

    def test_vise(self):
        ready = ("[INFO] script-thread inline hook installed at 0x00007FFEB5612550\n"
                 "[INFO] loaded plugin 'benchmark_flyover.asi'\n")
        self.assertEqual(self.state(ready, "vise"), "ready")
        self.assertEqual(self.state(ready.splitlines()[0] + "\n", "vise"), "waiting")
        inert = self.state("[WARN] script-thread inline hook skipped (prologue mismatch)\n", "vise")
        self.assertTrue(inert.startswith("inert: "))
        self.assertTrue(self.state(ready + "[INFO] DX12 ImGui overlay installed\n", "vise").startswith("inert"))
        self.assertEqual(self.state("plugin directory load complete: loaded=0, failed=1\n", "vise"),
                         "inert: VISE loaded no plugin")

    def test_log_tail(self):
        write(self.log, "one\n\ntwo\nthree\nfour\n")
        self.assertEqual(providers.hook_log_tail(self.log), "two | three | four")
        self.assertEqual(providers.hook_log_tail(os.path.join(self.folder, "none.log")), "")


class StageTest(unittest.TestCase):
    def setUp(self):
        self.work = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.work)
        self.run_dir = os.path.join(self.work, "runs", "r1")
        os.makedirs(self.run_dir)
        self.host = {"host_dir": os.path.join(self.work, "hosts", "vodka-shvi")}
        write(os.path.join(self.host["host_dir"], "vodka.exe"), b"MZ")

    def vendor(self):
        kelvaroq = os.path.join(self.work, "vendor", "kelvaroq")
        write(os.path.join(kelvaroq, "hook", "shvi_core.dll"), b"hook")
        write(os.path.join(kelvaroq, "hook", "natives", "1794606036.json"), b"{}")
        write(os.path.join(kelvaroq, "hook", "revision.txt"), b"rev\n")
        write(os.path.join(kelvaroq, "plugins", providers.PLUGIN_NAME), b"plugin")
        vise = os.path.join(self.work, "vendor", "vise")
        for name in providers.VISE_ROOT_FILES:
            write(os.path.join(vise, name), name.encode("ascii"))
        write(os.path.join(vise, "profiles", "1.0.2.1.json"), b"{}")
        write(os.path.join(vise, "profiles", "natives.1.0.2.1.json"), b"{}")
        write(os.path.join(vise, "plugins", "vise-luau.asi"), b"luau")

    def test_combinations(self):
        self.assertIsNone(providers.check_combination("shvi", "keys"))
        self.assertIsNone(providers.check_combination("shvi", "script"))
        self.assertIsNone(providers.check_combination("vise", "script"))
        self.assertIn("needs provider shvi", providers.check_combination("vise", "keys"))
        self.assertIn("unknown provider", providers.check_combination("luau", "keys"))
        self.assertIn("unknown input", providers.check_combination("shvi", "mouse"))
        cfg = core_support.fake_config(self.work)
        with self.assertRaises(providers.ProviderError):
            providers.stage("vise", cfg, self.host, self.run_dir, "keys")

    def test_shvi_environment(self):
        cfg = core_support.fake_config(self.work)
        staged = providers.stage("shvi", cfg, self.host, self.run_dir, "keys")
        root = os.path.join(self.run_dir, "shvi")
        self.assertEqual(staged["env"], {
            "RBENCH_PROXY": "1", "RBENCH_HOOK_DLL": os.path.join(root, "shvi_core.dll"),
            "RBENCH_PROXY_LOG": os.path.join(self.run_dir, "proxy.log"), "BENCHMARK_SHVI_ROOT": self.run_dir,
            "RBENCH_KEYS_FILE": os.path.join(self.run_dir, "keys.txt")})
        self.assertEqual(staged["hook_log"], os.path.join(root, "shvi.log"))
        self.assertTrue(os.path.isfile(os.path.join(root, "overlay.off")))
        script = providers.stage("shvi", cfg, self.host, os.path.join(self.work, "runs", "r2"), "script")
        self.assertNotIn("RBENCH_KEYS_FILE", script["env"])

    @unittest.skipUnless(os.path.isfile(providers.proxy_build_path()), "the proxy DLL is not built")
    def test_shvi_staging_copies_the_hook_folder_and_the_proxy(self):
        self.vendor()
        cfg = core_support.fake_config(self.work, fake=False)
        # An earlier start's log and a stray plugin in the vendor copy never reach the run.
        write(os.path.join(self.work, "vendor", "kelvaroq", "hook", "plugins", "hello.asi"), b"stray")
        write(os.path.join(self.work, "vendor", "kelvaroq", "hook", "shvi.log"), b"old log")
        providers.stage("shvi", cfg, self.host, self.run_dir, "keys")
        root = os.path.join(self.run_dir, "shvi")
        self.assertEqual(sorted(os.listdir(os.path.join(root, "plugins"))), [providers.PLUGIN_NAME])
        self.assertFalse(os.path.exists(os.path.join(root, "shvi.log")))
        for name in ("shvi_core.dll", "revision.txt", os.path.join("natives", "1794606036.json"), "overlay.off"):
            self.assertTrue(os.path.isfile(os.path.join(root, name)), name)
        proxy = os.path.join(self.host["host_dir"], providers.PROXY_NAME)
        self.assertEqual(hosts.sha256_file(proxy), hosts.sha256_file(providers.proxy_build_path()))
        providers.unstage("shvi", cfg, self.host, self.run_dir)      # nothing to undo
        self.assertTrue(os.path.isfile(proxy))
        with self.assertRaises(providers.ProviderError):          # one hook folder per run
            providers.stage("shvi", cfg, self.host, self.run_dir, "keys")

    def test_shvi_staging_needs_the_vendor_files(self):
        cfg = core_support.fake_config(self.work, fake=False)
        with self.assertRaises(providers.ProviderError) as caught:
            providers.stage("shvi", cfg, self.host, self.run_dir, "keys")
        self.assertIn("bench.py setup", str(caught.exception))

    def test_vise_stage_and_unstage(self):
        self.vendor()
        cfg = core_support.fake_config(self.work, fake=False)
        folder = self.host["host_dir"]
        staged = providers.stage("vise", cfg, self.host, self.run_dir, "script")
        self.assertEqual(staged, {"env": {}, "hook_log": os.path.join(folder, providers.VISE_LOG)})
        for name in providers.VISE_ROOT_FILES + ("profiles/1.0.2.1.json", "plugins/" + providers.PLUGIN_NAME):
            self.assertTrue(os.path.isfile(os.path.join(folder, name.replace("/", os.sep))), name)
        self.assertFalse(os.path.exists(os.path.join(folder, "plugins", "vise-luau.asi")))
        with open(os.path.join(folder, providers.STAGED_RECORD), "r", encoding="utf-8") as handle:
            self.assertEqual(json.load(handle)["run_dir"], self.run_dir)
        write(os.path.join(folder, providers.VISE_LOG), "[INFO] vise log\n")
        providers.unstage("vise", cfg, self.host, self.run_dir)
        self.assertEqual(sorted(os.listdir(folder)), ["vodka.exe"])
        with open(os.path.join(self.run_dir, "hook.log"), "r", encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "[INFO] vise log\n")
        providers.unstage("vise", cfg, self.host, self.run_dir)      # twice is harmless

    def test_leftovers_of_a_crashed_vise_run_are_removed(self):
        self.vendor()
        cfg = core_support.fake_config(self.work, fake=False)
        providers.stage("vise", cfg, self.host, self.run_dir, "script")
        self.assertEqual(providers.unstage_leftovers(cfg), [])
        self.assertEqual(sorted(os.listdir(self.host["host_dir"])), ["vodka.exe"])


if __name__ == "__main__":
    unittest.main()
