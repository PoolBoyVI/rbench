# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import hashlib
import json
import unittest
from unittest import mock

import core_support
from rbench import hosts, paths, providers, vendor
from test_vendor import PACK_FILES, make_hook_pack, no_pins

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


class ProxyPathTest(unittest.TestCase):
    def test_a_checkout_and_an_installed_rbench(self):
        with mock.patch.dict(os.environ, {paths.LAUNCHER_ENV: ""}):
            self.assertEqual(providers.proxy_build_path(),
                             os.path.join(paths.app_root(), "proxy", "build", providers.PROXY_NAME))
        install = os.path.join("C:\\some folder", "rbench")
        with mock.patch.dict(os.environ, {paths.LAUNCHER_ENV: os.path.join(install, "rbench.exe")}):
            self.assertEqual(providers.proxy_build_path(), os.path.join(install, "proxy", providers.PROXY_NAME))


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


VISE_FILES = {
    "xinput1_4.dll": b"MZ constructed proxy",
    "vise_core.dll": b"MZ constructed vise core",
    "profiles/1.0.2.1.json": b"{}",
    "profiles/natives.1.0.2.1.json": b"{}",
    "licenses/VISE.txt": b"constructed",
    "licenses/vicehook.txt": b"constructed",
    "licenses/Luau.txt": b"constructed",
}


class StageTest(unittest.TestCase):
    def setUp(self):
        self.work = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.work)
        self.run_dir = os.path.join(self.work, "runs", "r1")
        os.makedirs(self.run_dir)
        self.host = {"host_dir": os.path.join(self.work, "hosts", "vodka-shvi")}
        write(os.path.join(self.host["host_dir"], "vodka.exe"), b"MZ")
        self.pack = os.path.join(self.work, "hookpack")
        self.proxy = os.path.join(self.work, "proxy", "build", providers.PROXY_NAME)
        write(self.proxy, b"MZ constructed rbench proxy")
        for patcher in (no_pins(), mock.patch.object(providers, "proxy_build_path", return_value=self.proxy)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def cfg(self, fake=False):
        cfg = core_support.fake_config(self.work, fake=fake)
        cfg["hook_pack_dir"] = self.pack
        return cfg

    def vendor(self):
        """The hook pack and an installed VISE, both constructed."""
        make_hook_pack(self.pack)
        vise = vendor.vise_dir(self.cfg(), vendor.VISE_VERSION)
        for name, data in VISE_FILES.items():
            write(os.path.join(vise, *name.split("/")), data)
        write(os.path.join(vise, "SHA256SUMS.txt"), "".join(
            "%s  %s\n" % (hashlib.sha256(data).hexdigest(), name) for name, data in VISE_FILES.items()))
        write(os.path.join(vise, "vise.ini"), vendor.VISE_INI)
        write(os.path.join(vise, "rbench-vise.json"), "{}")
        write(os.path.join(vise, "plugins", "vise-luau.asi"), b"luau")

    def test_combinations(self):
        self.assertIsNone(providers.check_combination("shvi", "keys"))
        self.assertIsNone(providers.check_combination("shvi", "script"))
        self.assertIsNone(providers.check_combination("vise", "script"))
        self.assertIn("needs provider shvi", providers.check_combination("vise", "keys"))
        self.assertIn("unknown provider", providers.check_combination("luau", "keys"))
        self.assertIn("unknown input", providers.check_combination("shvi", "mouse"))
        with self.assertRaises(providers.ProviderError):
            providers.stage("vise", self.cfg(fake=True), self.host, self.run_dir, "keys")

    def test_shvi_environment(self):
        cfg = self.cfg(fake=True)
        staged = providers.stage("shvi", cfg, self.host, self.run_dir, "keys")
        root = os.path.join(self.run_dir, "shvi")
        self.assertEqual(staged["env"], {
            "RBENCH_PROXY": "1", "RBENCH_HOOK_DLL": os.path.join(root, "shvi_core.dll"),
            "RBENCH_PROXY_LOG": os.path.join(self.run_dir, "proxy.log"),
            "RBENCH_KEYS_FILE": os.path.join(self.run_dir, "keys.txt")})
        self.assertNotIn("BENCHMARK_SHVI_ROOT", staged["env"])
        self.assertEqual(staged["hook_log"], os.path.join(root, "shvi.log"))
        self.assertTrue(os.path.isfile(os.path.join(root, "overlay.off")))
        self.assertTrue(os.path.isfile(os.path.join(root, "crash_report.off")))
        script = providers.stage("shvi", cfg, self.host, os.path.join(self.work, "runs", "r2"), "script")
        self.assertNotIn("RBENCH_KEYS_FILE", script["env"])

    def test_shvi_staging_copies_the_three_hook_files_and_the_proxy(self):
        self.vendor()
        cfg = self.cfg()
        # Other files of the pack, and a stray plugin or an old log beside it, never reach the run.
        write(os.path.join(self.pack, "plugins", "hello.asi"), b"stray")
        write(os.path.join(self.pack, "shvi.log"), b"old log")
        staged = providers.stage("shvi", cfg, self.host, self.run_dir, "keys")
        self.assertNotIn("BENCHMARK_SHVI_ROOT", staged["env"])
        root = os.path.join(self.run_dir, "shvi")
        found = sorted(os.path.relpath(os.path.join(base, name), root).replace("\\", "/")
                       for base, _, names in os.walk(root) for name in names)
        self.assertEqual(found, ["crash_report.off", "natives/1794606036.json", "overlay.off",
                                 "plugins/benchmark_flyover.asi", "shvi_core.dll"])
        for name in ("shvi_core.dll", "natives/1794606036.json", "plugins/benchmark_flyover.asi"):
            with open(os.path.join(root, *name.split("/")), "rb") as handle:
                self.assertEqual(handle.read(), PACK_FILES[name], name)
        proxy = os.path.join(self.host["host_dir"], providers.PROXY_NAME)
        self.assertEqual(hosts.sha256_file(proxy), hosts.sha256_file(self.proxy))
        providers.unstage("shvi", cfg, self.host, self.run_dir)      # nothing to undo
        self.assertTrue(os.path.isfile(proxy))
        with self.assertRaises(providers.ProviderError):          # one hook folder per run
            providers.stage("shvi", cfg, self.host, self.run_dir, "keys")

    @unittest.skipUnless(os.path.isfile(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                                     "proxy", "build", providers.PROXY_NAME)),
                         "the proxy DLL is not built")
    def test_the_built_proxy_is_put_beside_the_host(self):
        self.vendor()
        built = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "proxy", "build",
                             providers.PROXY_NAME)
        with mock.patch.object(providers, "proxy_build_path", return_value=built):
            providers.stage("shvi", self.cfg(), self.host, self.run_dir, "script")
        proxy = os.path.join(self.host["host_dir"], providers.PROXY_NAME)
        self.assertEqual(hosts.sha256_file(proxy), hosts.sha256_file(built))

    def test_shvi_staging_needs_a_verified_hook_pack(self):
        cfg = self.cfg()
        with self.assertRaises(providers.ProviderError) as caught:
            providers.stage("shvi", cfg, self.host, self.run_dir, "keys")
        self.assertIn("the hook pack is missing", str(caught.exception))
        self.assertFalse(os.path.exists(os.path.join(self.run_dir, "shvi")))
        self.vendor()
        with open(os.path.join(self.pack, "plugins", "benchmark_flyover.asi"), "r+b") as handle:
            handle.write(b"X")
        with self.assertRaises(providers.ProviderError) as caught:
            providers.stage("shvi", cfg, self.host, self.run_dir, "keys")
        self.assertIn("plugins/benchmark_flyover.asi", str(caught.exception))
        self.assertFalse(os.path.exists(os.path.join(self.run_dir, "shvi")))

    def test_vendor_paths(self):
        paths = providers.vendor_paths(self.cfg())
        self.assertEqual(paths["hook_pack_dir"], self.pack)
        self.assertEqual(paths["hook"], os.path.join(self.pack, "shvi_core.dll"))
        self.assertEqual(paths["natives"], os.path.join(self.pack, "natives", "1794606036.json"))
        self.assertEqual(paths["plugin"], os.path.join(self.pack, "plugins", providers.PLUGIN_NAME))
        self.assertEqual(paths["vise_dir"], os.path.join(self.work, "vendor", "vise", vendor.VISE_VERSION))
        self.assertNotIn("save_dir", paths)

    def test_vise_stage_and_unstage(self):
        self.vendor()
        cfg = self.cfg()
        folder = self.host["host_dir"]
        staged = providers.stage("vise", cfg, self.host, self.run_dir, "script")
        self.assertEqual(staged, {"env": {}, "hook_log": os.path.join(folder, providers.VISE_LOG)})
        for name in providers.VISE_ROOT_FILES + ("profiles/1.0.2.1.json", "plugins/" + providers.PLUGIN_NAME):
            self.assertTrue(os.path.isfile(os.path.join(folder, name.replace("/", os.sep))), name)
        with open(os.path.join(folder, "vise.ini"), "r", encoding="utf-8") as handle:
            self.assertEqual(handle.read(), vendor.VISE_INI)
        with open(os.path.join(folder, "plugins", providers.PLUGIN_NAME), "rb") as handle:
            self.assertEqual(handle.read(), PACK_FILES["plugins/benchmark_flyover.asi"])
        self.assertFalse(os.path.exists(os.path.join(folder, "plugins", "vise-luau.asi")))
        with open(os.path.join(folder, providers.STAGED_RECORD), "r", encoding="utf-8") as handle:
            self.assertEqual(json.load(handle)["run_dir"], self.run_dir)
        write(os.path.join(folder, providers.VISE_LOG), "[INFO] vise log\n")
        providers.unstage("vise", cfg, self.host, self.run_dir)
        self.assertEqual(sorted(os.listdir(folder)), ["vodka.exe"])
        with open(os.path.join(self.run_dir, "hook.log"), "r", encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "[INFO] vise log\n")
        providers.unstage("vise", cfg, self.host, self.run_dir)      # twice is harmless

    def test_vise_needs_its_install(self):
        make_hook_pack(self.pack)
        with self.assertRaises(providers.ProviderError) as caught:
            providers.stage("vise", self.cfg(), self.host, self.run_dir, "script")
        self.assertIn("VISE is not ready", str(caught.exception))
        self.assertEqual(sorted(os.listdir(self.host["host_dir"])), ["vodka.exe"])

    def test_leftovers_of_a_crashed_vise_run_are_removed(self):
        self.vendor()
        cfg = self.cfg()
        providers.stage("vise", cfg, self.host, self.run_dir, "script")
        self.assertEqual(providers.unstage_leftovers(cfg), [])
        self.assertEqual(sorted(os.listdir(self.host["host_dir"])), ["vodka.exe"])

    def library_host(self):
        """A library build's host (<library>\\runners\\<id>\\hosts\\<key>-vise) with a runner exe in it."""
        runner = os.path.join(self.work, "library", "runners", "my-vodka")
        write(os.path.join(runner, "runner.json"), "{}")
        host = {"host_dir": os.path.join(runner, "hosts", "rel-v1.0-0123abcd-vise")}
        write(os.path.join(host["host_dir"], "vodka.exe"), b"MZ")
        return host

    def stage_both(self, cfg):
        """VISE staged into the old-form host and into a library host, each for a run of its own, with a log."""
        library_host = self.library_host()
        library_run = os.path.join(self.work, "runs", "r2")
        os.makedirs(library_run)
        for host, run_dir in ((self.host, self.run_dir), (library_host, library_run)):
            providers.stage("vise", cfg, host, run_dir, "script")
            write(os.path.join(host["host_dir"], providers.VISE_LOG), "[INFO] log of %s\n" % os.path.basename(run_dir))
        return library_host, library_run

    def test_leftovers_in_library_hosts_are_removed_too(self):
        self.vendor()
        cfg = self.cfg()
        library_host, library_run = self.stage_both(cfg)
        self.assertTrue(os.path.isfile(os.path.join(library_host["host_dir"], providers.STAGED_RECORD)))
        # Without WP-E2's hosts.host_dirs the same rule is applied here.
        with mock.patch.object(hosts, "host_dirs", None, create=True):
            self.assertEqual(providers.unstage_leftovers(cfg), [])
        for host, run_dir in ((self.host, self.run_dir), (library_host, library_run)):
            self.assertEqual(sorted(os.listdir(host["host_dir"])), ["vodka.exe"])
            with open(os.path.join(run_dir, "hook.log"), "r", encoding="utf-8") as handle:
                self.assertEqual(handle.read(), "[INFO] log of %s\n" % os.path.basename(run_dir))

    def test_leftovers_use_the_host_list_of_the_hosts_module(self):
        self.vendor()
        cfg = self.cfg()
        library_host, _ = self.stage_both(cfg)
        listed = []

        def host_dirs(given):
            listed.append(given)
            return [library_host["host_dir"]]

        with mock.patch.object(hosts, "host_dirs", host_dirs, create=True):
            self.assertEqual(providers.unstage_leftovers(cfg), [])
        self.assertEqual(listed, [cfg])
        self.assertEqual(sorted(os.listdir(library_host["host_dir"])), ["vodka.exe"])
        self.assertIn(providers.STAGED_RECORD, os.listdir(self.host["host_dir"]))     # not listed, not touched

        def broken(given):
            raise OSError("constructed failure")

        with mock.patch.object(hosts, "host_dirs", broken, create=True):
            problems = providers.unstage_leftovers(cfg)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("could not be listed", problems[0])
        self.assertEqual(sorted(os.listdir(self.host["host_dir"])), ["vodka.exe"])  # cleaned by the own rule

    def test_an_unreadable_library_does_not_stop_the_clean_up(self):
        self.vendor()
        cfg = self.cfg()
        self.stage_both(cfg)
        from rbench import library
        with mock.patch.object(hosts, "host_dirs", None, create=True), \
                mock.patch.object(library, "runner_ids", side_effect=OSError("constructed failure")):
            problems = providers.unstage_leftovers(cfg)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("the runner library could not be read", problems[0])
        self.assertEqual(sorted(os.listdir(self.host["host_dir"])), ["vodka.exe"])


if __name__ == "__main__":
    unittest.main()
