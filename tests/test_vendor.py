import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import hashlib
import json
import shutil
import tempfile
import unittest

from rbench import vendor

REAL_INSTALL = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Kelvaroq")

THIRD_PARTY = """# Composants tiers

| Composant | Licence | Texte |
|---|---|---|
| Kelvaroq | GPL-3.0-or-later | `licenses/GPL-3.0.txt` |
| Greffons du benchmark VIrage, modifies par le studio (`native/benchmark/virage`) | MIT | `licenses/VIrage-MIT.txt` |
| ScriptHook VI (`native/benchmark/virage/shvi`) | GPL-3.0 | `licenses/ScriptHookVI-GPL-3.0.txt` |
| MinHook, dans ScriptHook VI | BSD-2-Clause | `licenses/ScriptHookVI-MinHook-BSD-2-Clause.txt` |
| Zydis et Zycore, dans ScriptHook VI | MIT | `licenses/ScriptHookVI-Zydis-MIT.txt`, `licenses/ScriptHookVI-Zycore-MIT.txt` |
| Base des natives de ScriptHook VI | CC BY 4.0 | `licenses/ScriptHookVI-Natives-CC-BY-4.0.txt` |
| MFG Unlocker (`native/mfg-unlocker`) | MIT | `licenses/MFG-Unlocker-MIT.txt` |
"""

LICENSE_NAMES = ("GPL-3.0.txt", "VIrage-MIT.txt", "ScriptHookVI-GPL-3.0.txt",
                 "ScriptHookVI-MinHook-BSD-2-Clause.txt", "ScriptHookVI-Zydis-MIT.txt",
                 "ScriptHookVI-Zycore-MIT.txt", "ScriptHookVI-Natives-CC-BY-4.0.txt", "MFG-Unlocker-MIT.txt")


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(data if isinstance(data, bytes) else data.encode("utf-8"))


def sha(data):
    return hashlib.sha256(data).hexdigest()


def tree_state(folder):
    """{relative path: (size, modification time, sha256)} of a folder."""
    state = {}
    for base, _dirs, names in os.walk(folder):
        for name in names:
            full = os.path.join(base, name)
            with open(full, "rb") as handle:
                digest = sha(handle.read())
            state[os.path.relpath(full, folder)] = (os.path.getsize(full), os.stat(full).st_mtime_ns, digest)
    return state


def make_install(root):
    """A small tree shaped like the Kelvaroq installation."""
    virage = os.path.join(root, "native", "benchmark", "virage")
    write(os.path.join(virage, "shvi", "shvi_core.dll"), b"MZ hook " * 100)
    write(os.path.join(virage, "shvi", "natives", "1794606036.json"), '{"natives": []}')
    write(os.path.join(virage, "shvi", "revision.txt"), "abcdef0123456789\nfeedface\n")
    write(os.path.join(virage, "shvi", "scenarios", "benchmark_flyover.asi"), b"MZ flyover " * 50)
    write(os.path.join(virage, "shvi", "scenarios", "benchmark_aircraft.asi"), b"MZ other scenario")
    write(os.path.join(virage, "shvi", "plugins", "hello_engine.asi"), b"MZ hello")
    write(os.path.join(virage, "save", "7952987A", "saves", "0009", "Player", "v44", "0"), b"save zero " * 20)
    write(os.path.join(virage, "save", "7952987A", "saves", "0009", "Player", "v44", "manifest"), b"manifest")
    write(os.path.join(virage, "tracks.json"), json.dumps({
        "format": "kelvaroq-virage-tracks", "virage_commit": "c0ffee",
        "routes": [{"name": "virage-reference", "track_sha256": "5ca1ab1e", "zones": []}]}))
    write(os.path.join(root, "native", "build.json"), json.dumps({"revision": "0123456789abcdef0123"}))
    write(os.path.join(root, "native", "kelvaroq-engine.exe"), b"MZ engine")
    write(os.path.join(root, "THIRD_PARTY.md"), THIRD_PARTY)
    write(os.path.join(root, "RELEASE_NOTES.md"), "# Kelvaroq 9.9.9-test.1\n\nnotes\n")
    for name in LICENSE_NAMES:
        write(os.path.join(root, "licenses", name), "text of " + name)
    return root


PROFILE_HOME = ("0009000000000001", "00000000-0000-0000-0000-00007952987a")
PROFILE_NAME = "SettingsProfileSettings~0b4e25fca06268d0"


def make_profile_source(root, version="v8", home=PROFILE_HOME, marker=b""):
    """A player's data folder: a played game's saves with the settings profile container."""
    saves = os.path.join(root, "7952987A", "saves", *home)
    container = os.path.join(saves, PROFILE_NAME)
    write(os.path.join(container, version, "0"), b"profile zero " * 10 + marker)
    write(os.path.join(container, version, "1"), b"profile one " * 10 + marker)
    write(os.path.join(container, version, "manifest"), b"profile manifest" + marker)
    write(os.path.join(saves, "Player~333dc56ddffd8ea0", "v69", "0"), b"the player's own progress")
    write(os.path.join(root, "7952987A", "settings.ini"), "[picture]\n")
    write(os.path.join(root, "7952987A", "storage", "settings", "settings.xml"), "<settings/>")
    return container


class FakeInstallTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.mkdtemp(prefix="rbench-vendor-")
        self.install = make_install(os.path.join(self.temp, "Programs", "Kelvaroq"))
        self.work = os.path.join(self.temp, "work")
        os.makedirs(self.work)
        self.player_data = os.path.join(self.temp, "vodka-data")
        self.container = make_profile_source(self.player_data)
        self.cfg = {"work_dir": self.work, "profile_container": self.player_data,
                    "kelvaroq": {"install_dir": self.install, "data_dir": os.path.join(self.temp, "data"), "game": "1"}}
        self.root = os.path.join(self.work, "vendor", "kelvaroq")
        self.profile_root = os.path.join(self.work, "vendor", "profile")

    def tearDown(self):
        shutil.rmtree(self.temp, ignore_errors=True)

    def vendor_file(self, relative):
        return os.path.join(self.root, relative.replace("/", os.sep))

    def test_setup_copies_the_three_parts_with_a_manifest(self):
        before = tree_state(self.install)
        manifest = vendor.setup_vendor(self.cfg)
        self.assertEqual(tree_state(self.install), before, "the installation must only be read")
        self.assertEqual(manifest["action"], "created")
        self.assertEqual(manifest["schema"], "rbench-vendor-1")
        self.assertEqual(manifest["kelvaroq"]["version"], "9.9.9-test.1")
        self.assertEqual(manifest["kelvaroq"]["engine_revision"], "0123456789abcdef0123")
        self.assertEqual(manifest["kelvaroq"]["hook_revision"], "abcdef0123456789")
        self.assertEqual(manifest["kelvaroq"]["virage_commit"], "c0ffee")
        self.assertEqual(manifest["kelvaroq"]["track_sha256"], "5ca1ab1e")
        files = manifest["files"]
        expected = {
            "hook/shvi_core.dll", "hook/natives/1794606036.json", "hook/revision.txt",
            "plugins/benchmark_flyover.asi",
            "save/7952987A/saves/0009/Player/v44/0", "save/7952987A/saves/0009/Player/v44/manifest",
            "licenses/THIRD_PARTY.md", "licenses/VIrage-MIT.txt", "licenses/ScriptHookVI-GPL-3.0.txt",
            "licenses/ScriptHookVI-MinHook-BSD-2-Clause.txt", "licenses/ScriptHookVI-Zydis-MIT.txt",
            "licenses/ScriptHookVI-Zycore-MIT.txt", "licenses/ScriptHookVI-Natives-CC-BY-4.0.txt",
        }
        self.assertEqual(set(files), expected)
        on_disk = {name.replace(os.sep, "/") for name in tree_state(self.root)}
        self.assertEqual(on_disk, expected | {"manifest.json"})
        for relative, entry in files.items():
            with open(self.vendor_file(relative), "rb") as handle:
                data = handle.read()
            self.assertEqual(entry["size"], len(data), relative)
            self.assertEqual(entry["sha256"], sha(data), relative)
            with open(os.path.join(self.install, entry["source"].replace("/", os.sep)), "rb") as handle:
                self.assertEqual(handle.read(), data, relative)
        self.assertEqual(files["plugins/benchmark_flyover.asi"]["source"],
                         "native/benchmark/virage/shvi/scenarios/benchmark_flyover.asi")
        self.assertEqual(manifest["hook_sha256"], sha(b"MZ hook " * 100))
        self.assertEqual(manifest["plugin_sha256"], sha(b"MZ flyover " * 50))
        with open(os.path.join(self.root, "manifest.json"), "r", encoding="utf-8") as handle:
            stored = json.load(handle)
        for key in ("action", "changed", "vise_action", "profile_action", "profile_problem", "install_present"):
            self.assertNotIn(key, stored)
            manifest.pop(key)
        self.assertEqual(stored, manifest)
        self.assertEqual(vendor.verify_vendor(self.cfg), [])

    def test_manifest_names_origin_and_licence_of_each_part(self):
        files = vendor.setup_vendor(self.cfg)["files"]
        hook = files["hook/shvi_core.dll"]
        self.assertEqual(hook["license"], "GPL-3.0")
        self.assertIn("ScriptHook VI", hook["component"])
        self.assertEqual(hook["license_files"], [
            "licenses/ScriptHookVI-GPL-3.0.txt", "licenses/ScriptHookVI-MinHook-BSD-2-Clause.txt",
            "licenses/ScriptHookVI-Zydis-MIT.txt", "licenses/ScriptHookVI-Zycore-MIT.txt"])
        natives = files["hook/natives/1794606036.json"]
        self.assertEqual(natives["license"], "CC BY 4.0")
        self.assertEqual(natives["license_files"], ["licenses/ScriptHookVI-Natives-CC-BY-4.0.txt"])
        plugin = files["plugins/benchmark_flyover.asi"]
        self.assertEqual(plugin["license"], "MIT")
        self.assertIn("VIrage", plugin["component"])
        self.assertEqual(plugin["license_files"], ["licenses/VIrage-MIT.txt"])
        save = files["save/7952987A/saves/0009/Player/v44/0"]
        self.assertIsNone(save["license"])
        self.assertIn("no licence", save["license_note"])
        for name in files:
            for listed in files[name].get("license_files") or []:
                self.assertIn(listed, files, "a licence text named for %s was not copied" % name)

    def test_save_hash_is_reproducible_from_the_manifest(self):
        manifest = vendor.setup_vendor(self.cfg)
        lines = sorted("%s\t%d\t%s\n" % (name[len("save/"):], entry["size"], entry["sha256"])
                       for name, entry in manifest["files"].items() if name.startswith("save/"))
        self.assertEqual(manifest["save_sha256"], sha("".join(lines).encode("utf-8")))
        self.assertEqual(manifest["save_sha256"], vendor.tree_sha256(os.path.join(self.root, "save")))
        self.assertEqual(vendor.run_record(self.cfg), vendor.install_record(self.cfg))
        self.assertEqual(vendor.run_record(self.cfg)["save_sha256"], manifest["save_sha256"])

    def test_second_setup_keeps_an_intact_copy(self):
        vendor.setup_vendor(self.cfg)
        before = tree_state(self.root)
        again = vendor.setup_vendor(self.cfg)
        self.assertEqual(again["action"], "kept")
        self.assertEqual(again["changed"], [])
        self.assertEqual(tree_state(self.root), before)

    def test_force_copies_again(self):
        vendor.setup_vendor(self.cfg)
        self.assertEqual(vendor.setup_vendor(self.cfg, force=True)["action"], "updated")
        self.assertEqual(vendor.verify_vendor(self.cfg), [])

    def test_verify_reports_changed_missing_and_stray_files_in_words(self):
        vendor.setup_vendor(self.cfg)
        write(self.vendor_file("hook/shvi_core.dll"), b"tampered")
        os.remove(self.vendor_file("plugins/benchmark_flyover.asi"))
        write(self.vendor_file("hook/shvi.log"), b"a log the hook left")
        problems = vendor.verify_vendor(self.cfg)
        self.assertEqual(len(problems), 3, problems)
        changed = [p for p in problems if p.startswith("changed: ")]
        missing = [p for p in problems if p.startswith("missing: ")]
        stray = [p for p in problems if p.startswith("not in the manifest: ")]
        self.assertEqual(len(changed), 1)
        self.assertIn(self.vendor_file("hook/shvi_core.dll"), changed[0])
        self.assertIn(sha(b"tampered"), changed[0])
        self.assertIn(sha(b"MZ hook " * 100), changed[0])
        self.assertEqual(len(missing), 1)
        self.assertIn(self.vendor_file("plugins/benchmark_flyover.asi"), missing[0])
        self.assertEqual(len(stray), 1)
        self.assertIn(self.vendor_file("hook/shvi.log"), stray[0])
        repaired = vendor.setup_vendor(self.cfg)
        self.assertEqual(repaired["action"], "updated")
        self.assertEqual(vendor.verify_vendor(self.cfg), [])
        self.assertFalse(os.path.exists(self.vendor_file("hook/shvi.log")))

    def test_an_updated_installation_is_copied_again(self):
        first = vendor.setup_vendor(self.cfg)
        plugin = os.path.join(self.install, "native", "benchmark", "virage", "shvi", "scenarios",
                              "benchmark_flyover.asi")
        write(plugin, b"MZ flyover, next version")
        second = vendor.setup_vendor(self.cfg)
        self.assertEqual(second["action"], "updated")
        self.assertEqual(second["changed"], ["plugins/benchmark_flyover.asi"])
        self.assertEqual(second["plugin_sha256"], sha(b"MZ flyover, next version"))
        self.assertNotEqual(second["plugin_sha256"], first["plugin_sha256"])
        self.assertEqual(second["hook_sha256"], first["hook_sha256"])
        self.assertEqual(vendor.verify_vendor(self.cfg), [])

    def test_no_installation_is_said_clearly(self):
        shutil.rmtree(self.install)
        with self.assertRaises(vendor.VendorError) as caught:
            vendor.setup_vendor(self.cfg)
        text = str(caught.exception)
        self.assertIn("not installed", text)
        self.assertIn(self.install, text)
        self.assertIn("cannot fly", text)
        self.assertIn("analyse and compare", text)
        self.assertFalse(os.path.exists(os.path.join(self.work, "vendor", "kelvaroq")))
        problems = vendor.verify_vendor(self.cfg)
        self.assertEqual(len(problems), 1)
        self.assertIn("not set up", problems[0])
        self.assertIn("cannot fly", problems[0])
        self.assertEqual(vendor.run_record(self.cfg), {})

    def test_an_intact_copy_survives_the_installation(self):
        vendor.setup_vendor(self.cfg)
        shutil.rmtree(self.install)
        kept = vendor.setup_vendor(self.cfg)
        self.assertEqual(kept["action"], "kept")
        self.assertFalse(kept["install_present"])
        self.assertEqual(vendor.verify_vendor(self.cfg), [])
        with self.assertRaises(vendor.VendorError):
            vendor.setup_vendor(self.cfg, force=True)
        self.assertEqual(vendor.verify_vendor(self.cfg), [], "a refused forced copy must leave the old one")

    def test_an_installation_without_the_plugin_is_refused(self):
        os.remove(os.path.join(self.install, "native", "benchmark", "virage", "shvi", "scenarios",
                               "benchmark_flyover.asi"))
        with self.assertRaises(vendor.VendorError) as caught:
            vendor.setup_vendor(self.cfg)
        self.assertIn("benchmark_flyover.asi", str(caught.exception))
        self.assertFalse(os.path.exists(self.root))
        leftovers = [name for name in os.listdir(os.path.join(self.work)) if name != "vendor"]
        self.assertEqual(leftovers, [])

    def test_missing_licence_text_is_a_warning_not_a_failure(self):
        os.remove(os.path.join(self.install, "licenses", "VIrage-MIT.txt"))
        manifest = vendor.setup_vendor(self.cfg)
        self.assertEqual(len(manifest["warnings"]), 1)
        self.assertIn("licenses/VIrage-MIT.txt", manifest["warnings"][0])
        self.assertNotIn("licenses/VIrage-MIT.txt", manifest["files"])
        self.assertEqual(vendor.verify_vendor(self.cfg), [])

    def test_vendor_folder_inside_kelvaroq_is_refused(self):
        cfg = {"work_dir": os.path.join(self.install, "native"), "kelvaroq": dict(self.cfg["kelvaroq"])}
        before = tree_state(self.install)
        with self.assertRaises(vendor.VendorError):
            vendor.setup_vendor(cfg)
        self.assertEqual(tree_state(self.install), before)

    def test_vise_runtime_is_copied_when_it_exists(self):
        first = vendor.setup_vendor(self.cfg)
        self.assertIsNone(first["vise"])
        self.assertEqual(first["vise_action"], "absent")
        runtime = os.path.join(self.work, "vise", "runtime")
        write(os.path.join(runtime, "vise_core.dll"), b"MZ vise core")
        write(os.path.join(runtime, "xinput1_4.dll"), b"MZ vise proxy")
        write(os.path.join(runtime, "profiles", "1.0.2.1.json"), "{}")
        source_before = tree_state(runtime)
        second = vendor.setup_vendor(self.cfg)
        self.assertEqual(second["action"], "kept")
        self.assertEqual(second["vise_action"], "created")
        self.assertEqual(set(second["vise"]["files"]), {"vise_core.dll", "xinput1_4.dll", "profiles/1.0.2.1.json"})
        self.assertEqual(second["vise"]["files"]["vise_core.dll"]["sha256"], sha(b"MZ vise core"))
        self.assertEqual(tree_state(runtime), source_before)
        copy = os.path.join(self.work, "vendor", "vise")
        self.assertEqual({k: v[2] for k, v in tree_state(copy).items()},
                         {k: v[2] for k, v in source_before.items()})
        self.assertEqual(vendor.load_manifest(self.cfg)["vise"], second["vise"])
        self.assertEqual(vendor.verify_vendor(self.cfg), [])
        self.assertEqual(vendor.setup_vendor(self.cfg)["vise_action"], "kept")
        write(os.path.join(copy, "vise_core.dll"), b"changed")
        problems = vendor.verify_vendor(self.cfg)
        self.assertEqual(len(problems), 1)
        self.assertIn(os.path.join(copy, "vise_core.dll"), problems[0])
        self.assertEqual(vendor.setup_vendor(self.cfg)["vise_action"], "updated")
        self.assertEqual(vendor.verify_vendor(self.cfg), [])

    # -- the settings profile container (briefs\build\01-continue.md, section 3.1)

    def profile_file(self, version, name):
        return os.path.join(self.profile_root, "7952987A", "saves", *PROFILE_HOME, PROFILE_NAME, version, name)

    def test_profile_container_is_copied_with_its_hashes(self):
        source_before = tree_state(self.player_data)
        manifest = vendor.setup_vendor(self.cfg)
        self.assertEqual(tree_state(self.player_data), source_before, "the player's data must only be read")
        self.assertEqual(manifest["profile_action"], "created")
        self.assertIsNone(manifest["profile_problem"])
        profile = manifest["profile"]
        destination = "7952987A/saves/%s/%s/%s" % (PROFILE_HOME + (PROFILE_NAME,))
        self.assertEqual(profile["container"], destination)
        self.assertEqual(os.path.normcase(profile["source"]), os.path.normcase(self.container))
        self.assertEqual(os.path.normcase(profile["configured"]), os.path.normcase(self.player_data))
        self.assertTrue(profile["configured_explicitly"])
        expected = {destination + "/v8/" + name: data for name, data in (
            ("0", b"profile zero " * 10), ("1", b"profile one " * 10), ("manifest", b"profile manifest"))}
        self.assertEqual(set(profile["files"]), set(expected))
        for rel, data in expected.items():
            self.assertEqual(profile["files"][rel], {"size": len(data), "sha256": sha(data)})
        on_disk = {name.replace(os.sep, "/") for name in tree_state(self.profile_root)}
        self.assertEqual(on_disk, set(expected), "only the container, not the player's progress or settings")
        lines = sorted("v8/%s\t%d\t%s\n" % (name, len(data), sha(data)) for name, data in (
            ("0", b"profile zero " * 10), ("1", b"profile one " * 10), ("manifest", b"profile manifest")))
        self.assertEqual(profile["sha256"], sha("".join(lines).encode("utf-8")))
        self.assertEqual(profile["sha256"], vendor.tree_sha256(self.container))
        self.assertEqual(vendor.load_manifest(self.cfg)["profile"], profile)
        self.assertEqual(vendor.verify_vendor(self.cfg), [])
        again = vendor.setup_vendor(self.cfg)
        self.assertEqual(again["profile_action"], "kept")
        self.assertEqual(again["profile"], profile)

    def test_profile_container_is_found_by_its_name_in_any_version_folder(self):
        other = os.path.join(self.temp, "kovak-data")
        container = make_profile_source(other, version="v9")
        places = [other, os.path.join(other, "7952987A"), os.path.join(other, "7952987A", "saves"),
                  os.path.join(other, "7952987A", "saves", PROFILE_HOME[0]), container]
        for place in places:
            found, destination = vendor.find_profile_container(place)
            self.assertEqual(os.path.normcase(found), os.path.normcase(container), place)
            self.assertEqual(destination, "7952987A/saves/%s/%s/%s" % (PROFILE_HOME + (PROFILE_NAME,)))
        self.cfg["profile_container"] = container
        manifest = vendor.setup_vendor(self.cfg)
        self.assertEqual(sorted(name.rsplit("/", 2)[-2] for name in manifest["profile"]["files"]), ["v9"] * 3)
        self.assertTrue(os.path.isfile(self.profile_file("v9", "manifest")))
        self.assertEqual(vendor.verify_vendor(self.cfg), [])

    def test_missing_profile_container_is_said_by_setup_and_verify_in_words(self):
        self.cfg["profile_container"] = os.path.join(self.temp, "never-played")
        os.makedirs(os.path.join(self.temp, "never-played", "7952987A", "saves"))
        manifest = vendor.setup_vendor(self.cfg)
        self.assertEqual(manifest["action"], "created", "the hook, plugin and save are set up all the same")
        self.assertIsNone(manifest["profile"])
        self.assertEqual(manifest["profile_action"], "absent")
        text = manifest["profile_problem"]
        self.assertIn("no settings profile container", text)
        self.assertIn("never-played", text)
        self.assertIn("first-run setup", text)
        self.assertFalse(os.path.exists(self.profile_root))
        problems = vendor.verify_vendor(self.cfg)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("settings profile container is not set up", problems[0])
        self.assertIn("profile_container", problems[0])
        self.cfg["profile_container"] = self.player_data
        self.assertEqual(vendor.setup_vendor(self.cfg)["profile_action"], "created")
        self.assertEqual(vendor.verify_vendor(self.cfg), [])

    def test_an_unset_profile_source_is_reported_not_guessed(self):
        # Review finding S10: an empty profile_container used to mean a folder of the PC the tool was built on.
        cfg = dict(self.cfg)
        del cfg["profile_container"]
        self.assertEqual(vendor.profile_source(cfg), (None, False))
        manifest = vendor.setup_vendor(cfg)
        self.assertIsNone(manifest.get("profile"))
        self.assertIn("profile_container is not set", manifest["profile_problem"])
        cfg["profile_container"] = "relative\\folder"
        with self.assertRaises(vendor.VendorError):
            vendor.profile_source(cfg)

    def test_changed_profile_copy_is_reported_and_repaired(self):
        vendor.setup_vendor(self.cfg)
        write(self.profile_file("v8", "1"), b"the game wrote here")
        write(self.profile_file("v9", "0"), b"a stray version")
        problems = vendor.verify_vendor(self.cfg)
        self.assertEqual(len(problems), 2, problems)
        self.assertTrue(any(p.startswith("changed: ") and self.profile_file("v8", "1") in p for p in problems))
        self.assertTrue(any(p.startswith("not in the manifest: ") and "vendor\\profile" in p for p in problems))
        self.assertEqual(vendor.setup_vendor(self.cfg)["profile_action"], "updated")
        self.assertEqual(vendor.verify_vendor(self.cfg), [])

    def test_updated_profile_source_is_copied_again_and_a_lost_source_keeps_the_copy(self):
        first = vendor.setup_vendor(self.cfg)["profile"]
        make_profile_source(self.player_data, marker=b" after a change of settings")
        second = vendor.setup_vendor(self.cfg)
        self.assertEqual(second["profile_action"], "updated")
        self.assertNotEqual(second["profile"]["sha256"], first["sha256"])
        shutil.rmtree(self.player_data)
        third = vendor.setup_vendor(self.cfg)
        self.assertEqual(third["profile_action"], "kept")
        self.assertIn("does not exist", third["profile_problem"])
        self.assertEqual(third["profile"], second["profile"])
        self.assertEqual(vendor.verify_vendor(self.cfg), [])
        write(self.profile_file("v8", "0"), b"damaged while the source is gone")
        fourth = vendor.setup_vendor(self.cfg)
        self.assertEqual(fourth["profile_action"], "damaged")
        self.assertEqual(fourth["profile"], second["profile"], "the record stays, so the damage stays visible")
        problems = vendor.verify_vendor(self.cfg)
        self.assertEqual(len(problems), 1, problems)
        self.assertTrue(problems[0].startswith("changed: "))

    def test_several_containers_are_refused_unless_one_is_beside_the_save(self):
        make_profile_source(self.player_data, home=("0009000000000002", "other-id"))
        with self.assertRaises(vendor.VendorError) as caught:
            vendor.find_profile_container(self.player_data)
        self.assertIn("several", str(caught.exception))
        save = os.path.join(self.temp, "save")
        write(os.path.join(save, "7952987A", "saves", "0009000000000002", "other-id", "Player~1", "v1", "0"), b"x")
        found, destination = vendor.find_profile_container(self.player_data, save)
        self.assertIn("0009000000000002/other-id/", destination)

    def test_container_outside_a_data_folder_is_refused(self):
        loose = os.path.join(self.temp, PROFILE_NAME)
        write(os.path.join(loose, "v8", "0"), b"zero")
        with self.assertRaises(vendor.VendorError) as caught:
            vendor.find_profile_container(loose)
        self.assertIn("cannot tell where it belongs", str(caught.exception))

    def test_vendor_folder_inside_the_player_data_is_refused(self):
        cfg = dict(self.cfg, work_dir=os.path.join(self.player_data, "bench"))
        before = tree_state(self.player_data)
        with self.assertRaises(vendor.VendorError) as caught:
            vendor.setup_vendor(cfg)
        self.assertIn("profile_container", str(caught.exception))
        self.assertEqual(tree_state(self.player_data), before)

    def test_unreadable_manifest_is_reported(self):
        vendor.setup_vendor(self.cfg)
        write(os.path.join(self.root, "manifest.json"), "{ not json")
        problems = vendor.verify_vendor(self.cfg)
        self.assertEqual(len(problems), 1)
        self.assertIn("cannot be read", problems[0])
        self.assertEqual(vendor.setup_vendor(self.cfg)["action"], "created")
        self.assertEqual(vendor.verify_vendor(self.cfg), [])


KELVAROQ_INSTALLED = os.path.isfile(os.path.join(REAL_INSTALL, "kelvaroq-cli.exe"))


def configured_profile_source():
    """The player's data folder named by this PC's configuration (profile_container), or None."""
    try:
        from rbench.config import load_config
        value = load_config().get("profile_container")
    except Exception:
        return None
    return value if value and os.path.isdir(value) else None


REAL_PROFILE = configured_profile_source() if KELVAROQ_INSTALLED else None


@unittest.skipUnless(KELVAROQ_INSTALLED, "Kelvaroq is not installed on this PC")
class RealInstallTests(unittest.TestCase):
    """Once for real: this PC's installation into a temporary folder, never into the work folder."""

    def setUp(self):
        self.temp = tempfile.mkdtemp(prefix="rbench-vendor-real-")
        self.cfg = {"work_dir": self.temp,
                    "kelvaroq": {"install_dir": REAL_INSTALL,
                                 "data_dir": os.path.join(os.environ.get("APPDATA", ""), "Kelvaroq"), "game": "1"}}
        if REAL_PROFILE:
            self.cfg["profile_container"] = REAL_PROFILE
        else:
            self.cfg["profile_container"] = os.path.join(self.temp, "player-data")
            make_profile_source(self.cfg["profile_container"])

    def tearDown(self):
        shutil.rmtree(self.temp, ignore_errors=True)

    def listing(self):
        state = {}
        for part in (os.path.join("native", "benchmark"), "licenses"):
            for base, _dirs, names in os.walk(os.path.join(REAL_INSTALL, part)):
                for name in names:
                    full = os.path.join(base, name)
                    info = os.stat(full)
                    state[full] = (info.st_size, info.st_mtime_ns)
        for name in ("THIRD_PARTY.md", "RELEASE_NOTES.md", "Kelvaroq.exe"):
            info = os.stat(os.path.join(REAL_INSTALL, name))
            state[name] = (info.st_size, info.st_mtime_ns)
        return state

    def test_real_installation(self):
        before = self.listing()
        manifest = vendor.setup_vendor(self.cfg)
        self.assertEqual(self.listing(), before, "the installation must not change")
        self.assertEqual(manifest["action"], "created")
        self.assertEqual(vendor.verify_vendor(self.cfg), [])
        virage = os.path.join(REAL_INSTALL, "native", "benchmark", "virage")
        self.assertEqual(manifest["hook_sha256"], vendor.file_sha256(os.path.join(virage, "shvi", "shvi_core.dll")))
        self.assertEqual(manifest["plugin_sha256"],
                         vendor.file_sha256(os.path.join(virage, "shvi", "scenarios", "benchmark_flyover.asi")))
        self.assertEqual(manifest["save_sha256"], vendor.tree_sha256(os.path.join(virage, "save")))
        self.assertEqual(vendor.run_record(self.cfg), vendor.install_record(self.cfg))
        self.assertRegex(manifest["kelvaroq"]["version"] or "", r"^\d+\.\d+")
        self.assertRegex(manifest["kelvaroq"]["hook_revision"] or "", r"^[0-9a-f]{40}$")
        self.assertRegex(manifest["kelvaroq"]["engine_revision"] or "", r"^[0-9a-f]{40}$")
        files = manifest["files"]
        self.assertIn("GPL-3.0", files["hook/shvi_core.dll"]["license"])
        self.assertEqual(files["plugins/benchmark_flyover.asi"]["license"], "MIT")
        self.assertTrue(any(name.startswith("hook/natives/") and name.endswith(".json") for name in files))
        self.assertTrue(any(name.startswith("save/7952987A/") for name in files))
        self.assertIn("licenses/ScriptHookVI-GPL-3.0.txt", files)
        self.assertIn("licenses/VIrage-MIT.txt", files)
        self.assertEqual(manifest["warnings"], [])
        only_these = ("hook/", "plugins/", "save/", "licenses/")
        self.assertTrue(all(name.startswith(only_these) for name in files))
        self.assertEqual([name for name in files if name.startswith("plugins/")], ["plugins/benchmark_flyover.asi"])
        self.assertEqual(vendor.setup_vendor(self.cfg)["action"], "kept")

    @unittest.skipUnless(REAL_PROFILE, "no player data folder configured (profile_container in config.local.json)")
    def test_real_profile_container(self):
        """The settings profile container from the player's own data folder, read only, into a temporary folder."""
        container, destination = vendor.find_profile_container(REAL_PROFILE)
        self.assertTrue(os.path.basename(container).startswith(vendor.PROFILE_PREFIX))
        before = tree_state(container)
        manifest = vendor.setup_vendor(self.cfg)
        self.assertEqual(tree_state(container), before, "the player's data must not change")
        profile = manifest["profile"]
        self.assertEqual(profile["container"], destination)
        self.assertTrue(destination.startswith("7952987A/saves/"))
        self.assertEqual(profile["sha256"], vendor.tree_sha256(container))
        self.assertEqual({name[len(destination) + 1:].replace("/", os.sep) for name in profile["files"]},
                         set(before))
        for name, entry in profile["files"].items():
            self.assertEqual(entry["sha256"], before[name[len(destination) + 1:].replace("/", os.sep)][2])
        self.assertEqual(vendor.verify_vendor(self.cfg), [])


if __name__ == "__main__":
    unittest.main()
