# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import re
import tempfile
import unittest

from rbench import presets, runners, settings_ini

SOURCE_TABLES = {
    "alder": ("crates", "larp-game", "src", "settings.rs"),
    "birch": ("engine", "title", "src", "settings.rs"),
    "spruce": ("crates", "spruce-game", "src", "settings.rs"),
}
# The six title settings the presets pin at the title's Series X values, in the order of the runners' tables:
# gamma in [picture], the other five in [untested].
TITLE_PINS = ["gamma", "decoration_resolution_shift", "grass_lod", "shadow_alpha_tinted_shadows", "vehicle_hd_count",
              "manual_mip_bias"]
TITLE_PIN_VALUES = {"gamma": "15", "decoration_resolution_shift": "0", "grass_lod": "1",
                    "shadow_alpha_tinted_shadows": "on", "vehicle_hd_count": "2", "manual_mip_bias": "0"}
EXPECTED_KEYS = {
    "a": {
        "alder": ["display_mode", "frame_rate", "upscaler", "upscaler_mode", "upscaler_sharpening", "frame_generation",
                  "reflex", "texture_detail"] + TITLE_PINS,
        "spruce": ["frame_rate", "upscaler", "upscaler_mode", "upscaler_sharpening", "frame_generation", "reflex",
                   "texture_detail"] + TITLE_PINS,
    },
    "b": {
        "alder": ["display_mode", "frame_rate", "upscaler", "upscaler_sharpening", "frame_generation", "reflex",
                  "texture_detail"] + TITLE_PINS,
        "spruce": ["frame_rate", "upscaler", "upscaler_sharpening", "frame_generation", "reflex", "texture_detail"]
        + TITLE_PINS,
    },
}
for _preset in EXPECTED_KEYS.values():
    _preset["birch"] = _preset["alder"]


def _balanced(text, start, opening, closing):
    depth = 0
    in_string = False
    index = start
    while index < len(text):
        char = text[index]
        if in_string:
            if char == "\\":
                index += 1
            elif char == '"':
                in_string = False
        elif char == '"':
            in_string = True
        elif char == opening:
            depth += 1
        elif char == closing:
            depth -= 1
            if depth == 0:
                return index + 1
        index += 1
    raise ValueError("unbalanced")


def _split(body):
    parts, depth, current, in_string, index = [], 0, [], False, 0
    while index < len(body):
        char = body[index]
        if in_string:
            current.append(char)
            if char == "\\":
                current.append(body[index + 1])
                index += 1
            elif char == '"':
                in_string = False
        elif char == '"':
            in_string = True
            current.append(char)
        elif char in "([{":
            depth += 1
            current.append(char)
        elif char in ")]}":
            depth -= 1
            current.append(char)
        elif char == "," and depth == 0:
            parts.append("".join(current).strip())
            current = []
        else:
            current.append(char)
        index += 1
    if "".join(current).strip():
        parts.append("".join(current).strip())
    return parts


def _choices(expression, constants):
    expression = expression.strip()
    if expression in constants:
        return constants[expression]
    macro = re.match(r"degrees!\[(.*)\]\s*$", expression, re.S)
    if macro:
        return [value.strip() for value in macro.group(1).split(",") if value.strip()]
    return re.findall(r'c\(\s*"([^"]*)"', expression)


def options_in_source(path):
    """[(key, page, env name or None, [values])] of the SETTINGS table of a runner's settings.rs."""
    with open(path, "r", encoding="utf-8") as handle:
        text = "\n".join(line for line in handle.read().splitlines() if not line.lstrip().startswith("//"))
    constants = {}
    for found in re.finditer(r"const (\w+): &\[Choice\] = ", text):
        if text[found.end():found.end() + 2] == "&[":
            end = _balanced(text, found.end() + 1, "[", "]")
            constants[found.group(1)] = _choices(text[found.end():end], constants)
        else:
            constants[found.group(1)] = _choices(text[found.end():text.index(";", found.end())], constants)
    head = "pub const SETTINGS: &[Setting] = &["
    start = text.index(head) + len(head) - 1
    body = text[start + 1:_balanced(text, start, "[", "]") - 1]
    out = []
    for item in _split(body):
        if item.startswith("Setting {"):
            key = re.search(r'key:\s*"([^"]+)"', item).group(1)
            page = re.search(r"page:\s*Page::(\w+)", item).group(1).lower()
            env = re.search(r'env:\s*Some\("([^"]+)"\)', item)
            rest = item[re.search(r"choices:\s*", item).end():]
            if rest.startswith("&["):
                expression = rest[:_balanced(rest, 1, "[", "]")]
            elif rest.startswith("degrees!"):
                expression = rest[:_balanced(rest, rest.index("["), "[", "]")]
            else:
                expression = re.match(r"\w+", rest).group(0)
            out.append((key, page, env.group(1) if env else None, _choices(expression, constants)))
        else:
            call = re.match(r"(\w+)\(", item)
            arguments = _split(item[call.end():-1])
            expression = next(a for a in arguments[3:] if a.startswith("&[") or a in constants or a.startswith("degrees!"))
            out.append((arguments[0].strip('"'), call.group(1), None, _choices(expression, constants)))
    return out


REAL_DATA = "RBENCH_REAL_DATA"
SKIP_DIRS = {".git", "target", "node_modules", "__pycache__"}
_REAL_FOLDERS = None


def real_data_folders(depth=3):
    """Folders at most `depth` levels below the folders named in RBENCH_REAL_DATA (separated by os.pathsep): the
    opt-in to this PC's files, as in the other test files. Without it nothing is read."""
    global _REAL_FOLDERS
    if _REAL_FOLDERS is None:
        _REAL_FOLDERS = []
        for root in os.environ.get(REAL_DATA, "").split(os.pathsep):
            if not root.strip() or not os.path.isdir(root):
                continue
            root = os.path.abspath(root)
            top = root.rstrip(os.sep).count(os.sep)
            for folder, dirs, _files in os.walk(root):
                dirs[:] = sorted(name for name in dirs if name not in SKIP_DIRS)
                if folder.count(os.sep) - top >= depth:
                    dirs[:] = []
                _REAL_FOLDERS.append(folder)
    return _REAL_FOLDERS


# A runner's tree told apart from another fork of its family by the build id its program carries (design 4.2: alder
# is prefix LARP with build id ALDER); Birch and spruce have trees and prefixes of their own.
BUILD_ID_MARKERS = {"alder": "ALDER-BUILD-ID:"}


def _read_text(path):
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        return handle.read()


def _carries(folder, marker):
    """True when a Rust file of the tree's programs (apps\\) holds marker."""
    for parent, dirs, files in os.walk(os.path.join(folder, "apps")):
        dirs[:] = sorted(name for name in dirs if name not in SKIP_DIRS)
        if any(name.endswith(".rs") and marker in _read_text(os.path.join(parent, name)) for name in sorted(files)):
            return True
    return False


def source_dirs(runner):
    """The runner's source checkouts below the RBENCH_REAL_DATA folders, found by their content: the settings table
    at its place in the runner's tree, with variables of the runner's own prefix and, where the family shares the
    prefix, the runner's own build id. Never by a folder's name."""
    found = []
    marker = 'env: Some("%s_' % presets.PREFIXES[runner]
    for folder in real_data_folders():
        path = os.path.join(folder, *SOURCE_TABLES[runner])
        if not os.path.isfile(path):
            continue
        text = _read_text(path)
        if "pub const SETTINGS: &[Setting]" not in text or marker not in text:
            continue
        if runner in BUILD_ID_MARKERS and not _carries(folder, BUILD_ID_MARKERS[runner]):
            continue
        found.append(folder)
    return found


class WrittenFiles(unittest.TestCase):
    def test_each_preset_and_runner_parses_back_to_the_preset(self):
        for name in ("a", "b"):
            preset = presets.load_preset(name)
            for runner in settings_ini.RUNNERS:
                with self.subTest(preset=name, runner=runner):
                    text = settings_ini.render(preset, runner)
                    values, strays = settings_ini.parse(text)
                    self.assertEqual(strays, [])
                    self.assertEqual(list(values), EXPECTED_KEYS[name][runner])
                    self.assertEqual(values, settings_ini.runner_settings(preset, runner))
                    table = settings_ini.options(runner)
                    for key, value in values.items():
                        self.assertIn(value, table[key].values, key)
                    self.assertNotIn("resolution", values)
                    text.encode("ascii")
                    self.assertFalse(text.startswith("\ufeff"))
                    self.assertTrue(text.startswith("; rbench preset %s for %s" % (name, runner)))
                    self.assertIn("[picture]\n", text)
                    self.assertTrue(text.endswith("\n"))

    def test_preset_a_values(self):
        preset = presets.load_preset("a")
        self.assertEqual(settings_ini.runner_settings(preset, "alder"), {
            "display_mode": "borderless", "frame_rate": "60", "upscaler": "dlss", "upscaler_mode": "quality",
            "upscaler_sharpening": "off", "frame_generation": "off", "reflex": "off", "texture_detail": "full",
            **TITLE_PIN_VALUES})
        self.assertEqual(settings_ini.runner_settings(preset, "birch"), settings_ini.runner_settings(preset, "alder"))

    def test_title_pins_in_every_runner_and_preset(self):
        for name in ("a", "b"):
            preset = presets.load_preset(name)
            for runner in settings_ini.RUNNERS:
                values = settings_ini.runner_settings(preset, runner)
                self.assertEqual({key: values.get(key) for key in TITLE_PINS}, TITLE_PIN_VALUES, (name, runner))
                text = settings_ini.render(preset, runner)
                self.assertIn("\n[picture]\n", text)
                self.assertIn("\n[untested]\n", text)
                self.assertIn("\ngrass_lod = 1\n", text)

    def test_spruce_differs(self):
        for name in ("a", "b"):
            preset = presets.load_preset(name)
            spruce = settings_ini.runner_settings(preset, "spruce")
            alder = settings_ini.runner_settings(preset, "alder")
            self.assertNotIn("display_mode", spruce)
            self.assertIn("display_mode", alder)
            del alder["display_mode"]
            self.assertEqual(spruce, alder)
        self.assertNotIn("display_mode", settings_ini.options("spruce"))

    def test_preset_b_has_no_upscaler_mode(self):
        preset = presets.load_preset("b")
        for runner in settings_ini.RUNNERS:
            values = settings_ini.runner_settings(preset, runner)
            self.assertEqual(values["upscaler"], "off")
            self.assertNotIn("upscaler_mode", values)

    def test_write_settings_makes_the_file_and_its_folder(self):
        preset = presets.load_preset("a")
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "data", settings_ini.TITLE_FOLDER, "settings.ini")
            settings_ini.write_settings(preset, "birch", path)
            with open(path, "rb") as handle:
                raw = handle.read()
            self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))
            self.assertNotIn(b"\r", raw)
            self.assertEqual(settings_ini.read_settings(path), settings_ini.runner_settings(preset, "birch"))

    def test_untested_keys_go_under_their_own_header(self):
        preset = {"name": "x", "title": "t", "settings": {"taa": 1, "frame_rate": "60", "bvh_quality": "HIGH"}}
        text = settings_ini.render(preset, "spruce")
        self.assertEqual(text.splitlines()[1:], ["", "[picture]", "frame_rate = 60", "taa = 1", "", "[untested]", "bvh_quality = high"])


class Refusals(unittest.TestCase):
    def preset(self, **settings):
        return {"name": "x", "title": "t", "settings": settings}

    def test_unknown_key(self):
        with self.assertRaisesRegex(settings_ini.SettingsError, "no option 'display_mode'"):
            settings_ini.runner_settings(self.preset(display_mode="borderless"), "spruce")
        with self.assertRaisesRegex(settings_ini.SettingsError, "no option 'rain_fix'"):
            settings_ini.runner_settings(self.preset(rain_fix="off"), "birch")
        self.assertEqual(settings_ini.runner_settings(self.preset(rain_fix="off"), "alder"), {"rain_fix": "off"})

    def test_value_the_option_does_not_take(self):
        with self.assertRaisesRegex(settings_ini.SettingsError, "does not take 'native'"):
            settings_ini.runner_settings(self.preset(upscaler_mode="native"), "spruce")
        self.assertEqual(settings_ini.runner_settings(self.preset(upscaler_mode="native"), "alder"), {"upscaler_mode": "native"})
        with self.assertRaisesRegex(settings_ini.SettingsError, "does not take '20'"):
            settings_ini.runner_settings(self.preset(frame_rate=20), "spruce")
        with self.assertRaisesRegex(settings_ini.SettingsError, "does not take '120'"):
            settings_ini.runner_settings(self.preset(frame_rate=120), "alder")

    def test_resolution_is_never_written(self):
        with self.assertRaisesRegex(settings_ini.SettingsError, "RESOLUTION"):
            settings_ini.runner_settings(self.preset(resolution="3840x2160"), "alder")

    def test_default_is_left_out_and_spelling_is_the_runners(self):
        values = settings_ini.runner_settings(self.preset(upscaler="DLSS", reflex="default", frame_rate=60, texture_detail="Full"), "alder")
        self.assertEqual(values, {"frame_rate": "60", "upscaler": "dlss", "texture_detail": "full"})

    def test_no_settings_file_for_an_unknown_profile(self):
        with self.assertRaises(settings_ini.SettingsError):
            settings_ini.write_settings(presets.load_preset("a"), "no-such-profile", os.devnull)

    def test_all_problems_are_named_at_once(self):
        with self.assertRaises(settings_ini.SettingsError) as caught:
            settings_ini.runner_settings(self.preset(display_mode="borderless", frame_rate=20, resolution="1280x720"), "spruce")
        text = str(caught.exception)
        for part in ("display_mode", "'20'", "resolution"):
            self.assertIn(part, text)


class Tables(unittest.TestCase):
    def test_totals_are_those_the_runners_print(self):
        self.assertEqual([settings_ini.option_count(runner) for runner in settings_ini.RUNNERS], [116, 112, 96])

    def test_printed_values(self):
        self.assertEqual(settings_ini.printed_value("alder", "upscaler", "off"), "Game Default (TAAU)")
        self.assertEqual(settings_ini.printed_value("birch", "upscaler", "off"), "Game Default (TAAU)")
        self.assertEqual(settings_ini.printed_value("spruce", "upscaler", "off"), "off")
        self.assertEqual(settings_ini.printed_value("alder", "upscaler", "dlss"), "dlss")
        self.assertEqual(settings_ini.printed_value("alder", "reflex", "off"), "off")

    def test_environment_names_of_the_options(self):
        table = settings_ini.options("alder")
        self.assertEqual(table["resolution"].env, "RESOLUTION")
        self.assertEqual(table["upscaler_mode"].env, "UPSCALER_SCALE")
        self.assertIsNone(table["taa"].env)
        self.assertEqual(table["taa"].section, "picture")
        self.assertEqual(table["bvh_quality"].section, "untested")

    def test_the_parser_follows_the_runners_rules(self):
        text = "\ufeff; comment\n# other\n[picture]\nframe_rate = 60 ; note\nupscaler=dlss # x\n\n[untested]\ntaa = 1\nstray line\n[broken\n"
        values, strays = settings_ini.parse(text.lstrip("\ufeff"))
        self.assertEqual(values, {"frame_rate": "60", "upscaler": "dlss", "taa": "1"})
        self.assertEqual(strays, [9, 10])

    def test_tables_match_the_runners_sources(self):
        # Opt-in (RBENCH_REAL_DATA=<folder>[;<folder>...]): the source checkouts of the versions the tables follow.
        checked = 0
        for runner in settings_ini.RUNNERS:
            for folder in source_dirs(runner):
                checked += 1
                with self.subTest(runner=runner, folder=folder):
                    self.check_source_table(runner, folder)
        if not checked:
            self.skipTest("opt-in: set RBENCH_REAL_DATA to folders that hold the runners' source checkouts")

    def check_source_table(self, runner, folder):
        found = options_in_source(os.path.join(folder, *SOURCE_TABLES[runner]))
        table = settings_ini.options(runner)
        self.assertEqual([item[0] for item in found], list(table))
        prefix = presets.PREFIXES[runner] + "_"
        for key, page, env, values in found:
            option = table[key]
            self.assertEqual(option.values, tuple(values), key)
            self.assertEqual(option.section, page, key)
            self.assertEqual(option.env, env[len(prefix):] if env else None, key)


TEQUILA = runners.RunnerDef("tequila", "Tequila", runners.PROFILES["larp-generic"], "TEQUILA", "tequila.exe",
                            1200, 600, "rel-v1.0.0-01234567")


class GenericProfile(unittest.TestCase):
    """larp-generic (design 7.3.3): alder's table, keys the fork's exe does not know are dropped and named."""

    def test_the_table_and_block_are_alders(self):
        self.assertEqual(settings_ini.table_name(TEQUILA), "alder")
        self.assertEqual(settings_ini.table_name("larp-generic"), "alder")
        self.assertEqual(settings_ini.option_count(TEQUILA), settings_ini.option_count("alder"))
        a = presets.load_preset("a")
        self.assertEqual(settings_ini.runner_settings(a, TEQUILA), settings_ini.runner_settings(a, "alder"))
        a["runners"]["larp-generic"] = {"settings": {"reflex": "on"}}
        self.assertEqual(settings_ini.runner_settings(a, TEQUILA)["reflex"], "on")
        self.assertTrue(settings_ini.render(a, TEQUILA).startswith("; rbench preset a for tequila"))

    def test_keys_the_exe_does_not_know_are_dropped(self):
        a = presets.load_preset("a")
        every = settings_ini.runner_settings(a, "alder")
        known = set(every) - {"grass_lod", "manual_mip_bias"}
        self.assertEqual(settings_ini.dropped_settings(a, TEQUILA, known), ["grass_lod", "manual_mip_bias"])
        self.assertEqual(settings_ini.dropped_settings(a, TEQUILA, None), [])
        self.assertEqual(settings_ini.dropped_settings(a, "alder", known), [], "only a generic runner drops keys")
        with tempfile.TemporaryDirectory() as folder:
            exe = os.path.join(folder, "tequila.exe")
            with open(exe, "wb") as handle:
                handle.write(b"MZ\0" + b"\0".join(key.encode("ascii") for key in sorted(known))
                             + "\0upscaler_mode".encode("utf-16-le"))
            found = settings_ini.known_keys_of_exe(exe, list(every))
            self.assertEqual(found, known)
            self.assertIsNone(settings_ini.known_keys_of_exe(os.path.join(folder, "absent.exe"), ["x"]))
            path = os.path.join(folder, "data", settings_ini.TITLE_FOLDER, "settings.ini")
            result = settings_ini.write_settings(a, TEQUILA, path, found)
            self.assertEqual(result["dropped"], ["grass_lod", "manual_mip_bias"])
            self.assertNotIn("grass_lod", result["keys"])
            written = settings_ini.read_settings(path)
            self.assertNotIn("grass_lod", written)
            self.assertEqual(written["upscaler"], "dlss")


if __name__ == "__main__":
    unittest.main()
