# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""Presets: the rendering conditions of a run, stated once, and how each runner is put into them.

A preset is presets\<name>.json. Its `notes` list documents every key in plain sentences.
This module loads and validates the file, gives the environment variables a runner needs
for it, and knows which variables must not be set at all.

Everything here follows the runner's profile and prefix (runners.PROFILES), never its id: a
`runner` argument is a RunnerDef, or a profile name (vodka, kovak, yotikz; larp-generic with
`prefix=`). A preset's `runners.<profile>` block holds what differs for that profile; a
larp-generic runner takes `runners.larp-generic` when the preset has it, else vodka's block.

What the harness has to do with a preset for a runner of the family:

1. write settings.ini with settings_ini.write_settings(preset, runner, path);
2. add runner_env(preset, runner) to the runner's environment;
3. set nothing else that starts with the runner's prefix except the folders of
   harness_variables(runner). check_environment(preset, runner, env) answers with the
   problems of an environment block, and the checks run it on the `env` of run.json.

Why "nothing else" matters as much as the values: the runners take an environment variable
over the file for every option that has one (vodka crates\larp-hle\src\settings.rs:210-296),
Kovak v1.1.0 reads LARP_* names as its own (engine\configuration\src\environment.rs:10-59),
and vodka and Kovak hash every unknown PREFIX_* name into the identity of their pipeline
cache, so a stray variable silently changes the conditions or makes the start cold.
"""
import hashlib
import json
import os
import re

from rbench import paths, runners, settings_ini

PREFIXES = {"vodka": "LARP", "kovak": "KOVAK", "yotikz": "YOTIKZ"}
SOURCE_RUNNERS = ("vodka", "kovak", "yotikz")
PROFILE_NAMES = SOURCE_RUNNERS + ("larp-generic",)
RUNNERS = SOURCE_RUNNERS + ("kelvaroq",)
CONSOLES = ("series-x", "series-s")
# The preset a job uses when the settings name none (defaults.preset null): a (DLSS) on NVIDIA cards, b elsewhere.
DEFAULT_PRESET = {"nvidia": "a"}
FALLBACK_PRESET = "b"

_HARNESS_SUFFIXES = ("DATA_DIR", "CACHE_DIR", "SHADER_REPLACE", "DLSS_PATH", "STREAMLINE_DIR", "INPUT_SCRIPT")
_FORBIDDEN = {name: runners.FORBIDDEN_SUFFIXES[name] for name in PROFILE_NAMES}

_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
_VARIABLE = re.compile(r"^[A-Z][A-Z0-9_]*$")
_SIZE = re.compile(r"^\d+x\d+$")


class PresetError(ValueError):
    """A preset file is missing, unreadable or asks for something a runner does not have."""


def presets_dir():
    return paths.presets_dir()


def default_preset_name(gpu_vendor=None):
    """The preset of a job whose request and settings name none: a on NVIDIA cards (it uses DLSS), b elsewhere."""
    return DEFAULT_PRESET.get(str(gpu_vendor or "").lower(), FALLBACK_PRESET)


def list_presets():
    """The names of the preset files, sorted."""
    folder = presets_dir()
    if not os.path.isdir(folder):
        return []
    return sorted(name[:-5] for name in os.listdir(folder) if name.endswith(".json") and _NAME.match(name[:-5]))


def load_preset(name):
    """The preset presets\\<name>.json as a dict, validated, with the file's `sha256` added."""
    if not isinstance(name, str) or not _NAME.match(name):
        raise PresetError("%r is not a preset name (lower-case letters, digits, - and _)" % (name,))
    path = os.path.join(presets_dir(), name + ".json")
    try:
        with open(path, "rb") as handle:
            raw = handle.read()
    except OSError as error:
        known = ", ".join(list_presets()) or "none"
        raise PresetError("preset %r cannot be read (%s); presets here: %s" % (name, error, known)) from None
    try:
        preset = json.loads(raw.decode("utf-8-sig"))
    except ValueError as error:
        raise PresetError("preset %r is not valid JSON: %s" % (name, error)) from None
    validate(preset, name)
    preset["sha256"] = hashlib.sha256(raw).hexdigest()
    return preset


def _is_text_map(value):
    return isinstance(value, dict) and all(isinstance(key, str) for key in value)


def validate(preset, name=None):
    """Raise PresetError with every problem of the preset at once."""
    problems = []
    if not isinstance(preset, dict):
        raise PresetError("a preset is a JSON object")
    if name is not None and preset.get("name") != name:
        problems.append("`name` is %r but the file is %s.json" % (preset.get("name"), name))
    if not isinstance(preset.get("title"), str) or not preset.get("title"):
        problems.append("`title` is missing")
    notes = preset.get("notes")
    if not isinstance(notes, list) or not all(isinstance(note, str) for note in notes):
        problems.append("`notes` must be a list of sentences")
    if preset.get("console") not in CONSOLES:
        problems.append("`console` must be one of %s" % ", ".join(CONSOLES))
    for key in ("settings", "env", "expect"):
        if not _is_text_map(preset.get(key)):
            problems.append("`%s` must be an object" % key)
    blocks = preset.get("runners", {})
    if not isinstance(blocks, dict):
        problems.append("`runners` must be an object")
        blocks = {}
    for runner, own in blocks.items():
        if runner not in PROFILE_NAMES:
            problems.append("`runners.%s`: only the profiles %s have settings of their own here"
                            % (runner, ", ".join(PROFILE_NAMES)))
            continue
        if not isinstance(own, dict):
            problems.append("`runners.%s` must be an object" % runner)
            continue
        unknown = sorted(set(own) - {"settings_remove", "settings", "env", "env_remove", "expect"})
        if unknown:
            problems.append("`runners.%s` has unknown keys: %s" % (runner, ", ".join(unknown)))
        for key in ("settings_remove", "env_remove"):
            if not isinstance(own.get(key, []), list):
                problems.append("`runners.%s.%s` must be a list" % (runner, key))
        for key in ("settings", "env", "expect"):
            if not _is_text_map(own.get(key, {})):
                problems.append("`runners.%s.%s` must be an object" % (runner, key))
    kelvaroq = preset.get("kelvaroq")
    if not isinstance(kelvaroq, dict):
        problems.append("`kelvaroq` must be an object")
    else:
        if kelvaroq.get("console") not in CONSOLES:
            problems.append("`kelvaroq.console` must be one of %s" % ", ".join(CONSOLES))
        if kelvaroq.get("profile") is not None and not isinstance(kelvaroq.get("profile"), str):
            problems.append("`kelvaroq.profile` must be a profile name or null")
        if not _is_text_map(kelvaroq.get("set", {})):
            problems.append("`kelvaroq.set` must be an object")
        if not _is_text_map(kelvaroq.get("expect", {})):
            problems.append("`kelvaroq.expect` must be an object")
    if problems:
        raise PresetError("preset %s: %s" % (name or preset.get("name") or "?", "; ".join(problems)))
    for runner in PROFILE_NAMES:
        try:
            settings_ini.runner_settings(preset, runner)
            _suffix_env(preset, runner, _target(runner, "LARP")[1])
        except (settings_ini.SettingsError, PresetError) as error:
            problems.append(str(error))
    expect = preset["expect"]
    for key in ("output", "render"):
        if expect.get(key) is not None and not _SIZE.match(str(expect[key])):
            problems.append("`expect.%s` must be WIDTHxHEIGHT or null" % key)
    if "output" not in expect or expect.get("output") is None:
        problems.append("`expect.output` is missing")
    if not isinstance(expect.get("frame_rate"), int) or isinstance(expect.get("frame_rate"), bool) \
            or expect.get("frame_rate") <= 0:
        problems.append("`expect.frame_rate` must be a whole number of frames a second")
    if expect.get("console") != preset["console"]:
        problems.append("`expect.console` and `console` differ")
    checked = [("expect", expect), ("kelvaroq.expect", (preset.get("kelvaroq") or {}).get("expect") or {})]
    checked += [("runners.%s.expect" % runner, (own or {}).get("expect") or {}) for runner, own in blocks.items()]
    for where, block in checked:
        problems.extend(_title_settings_problems(block.get("title_settings"), where))
    if problems:
        raise PresetError("preset %s: %s" % (name or preset.get("name") or "?", "; ".join(problems)))


def _title_settings_problems(block, where):
    """`title_settings`: {field: value}, a field being a path of the title's settings.xml
    ("advancedGraphics/grassLod") or a runner's option key ("grass_lod"); see gamesettings.py."""
    if block is None:
        return []
    if not _is_text_map(block):
        return ["`%s.title_settings` must be an object" % where]
    bad = [key for key, value in block.items()
           if not key.strip() or isinstance(value, (dict, list)) or value is None]
    if bad:
        return ["`%s.title_settings`: %s must each name a field and give one value" % (where, ", ".join(bad))]
    return []


def _target(runner, prefix=None):
    """(profile, prefix) of a runner: a RunnerDef, or a profile name (larp-generic needs prefix=)."""
    if isinstance(runner, runners.RunnerDef):
        if runner.kind == "kelvaroq":
            return "kelvaroq", None
        return runner.profile.name, (prefix or runner.prefix)
    if runner == "kelvaroq":
        return "kelvaroq", None
    if runner in PREFIXES:
        return runner, (prefix or PREFIXES[runner])
    if runner == "larp-generic":
        if not prefix:
            raise PresetError("a runner of the generic profile needs its environment prefix")
        return runner, prefix
    raise PresetError("%r is not a runner profile (%s)" % (runner, ", ".join(PROFILE_NAMES)))


def _need_source(runner, prefix=None):
    profile, prefix = _target(runner, prefix)
    if profile == "kelvaroq":
        raise PresetError("kelvaroq is not a runner of the family (%s)" % ", ".join(PROFILE_NAMES))
    return profile, prefix


def _block(preset, profile):
    return settings_ini.preset_block(preset, profile)


def _suffix_env(preset, runner, prefix=None):
    profile, prefix = _need_source(runner, prefix)
    own = _block(preset, profile)
    merged = {}
    for name, value in (preset.get("env") or {}).items():
        merged[name] = value
    for name in own.get("env_remove") or []:
        merged.pop(name, None)
    for name, value in (own.get("env") or {}).items():
        merged[name] = value
    family = tuple(p + "_" for p in list(PREFIXES.values()) + [prefix])
    for name, value in merged.items():
        if not _VARIABLE.match(name):
            raise PresetError("variable name %r: give it in capitals, without the runner's prefix" % name)
        if name.startswith(family):
            raise PresetError("variable name %r: give it without the runner's prefix" % name)
        if name in _HARNESS_SUFFIXES:
            raise PresetError("%s_%s belongs to the harness, not to a preset" % (prefix, name))
        if not isinstance(value, (str, int)) or isinstance(value, bool):
            raise PresetError("variable %s must be text or a whole number" % name)
    return {name: str(value) for name, value in merged.items()}


def runner_env(preset, runner, prefix=None):
    """The preset's variables for a runner, with full names: {"LARP_RESOLUTION": "3840x2160", ...}; a generic
    runner's with its own prefix ({"TEQUILA_RESOLUTION": ...}).

    Empty for kelvaroq, which takes its settings on the command line (kelvaroq_plan) and must
    be started without any KELVAROQ_* variable.
    """
    profile, prefix = _target(runner, prefix)
    if profile == "kelvaroq":
        return {}
    return {"%s_%s" % (prefix, name): value for name, value in _suffix_env(preset, runner, prefix).items()}


def runner_expect(preset, runner, prefix=None):
    """What the checks expect for this runner: the preset's `expect` with the profile's own differences."""
    profile, _prefix = _target(runner, prefix or ("LARP" if runner == "larp-generic" else None))
    expect = dict(preset.get("expect") or {})
    if profile == "kelvaroq":
        own = (preset.get("kelvaroq") or {}).get("expect") or {}
    else:
        own = _block(preset, profile).get("expect") or {}
    expect.update(own)
    return expect


def kelvaroq_plan(preset):
    """How the preset reaches kelvaroq-cli bench: {"console": ..., "profile": name or None, "set": {key: value}}."""
    block = preset.get("kelvaroq") or {}
    return {
        "console": block.get("console") or preset.get("console"),
        "profile": block.get("profile"),
        "set": {str(key): str(value) for key, value in (block.get("set") or {}).items()},
    }


def forbidden_prefixes(runner=None):
    """Prefixes of inherited variables that must not reach a runner (specification 5.1, point 1); with a runner,
    its own prefix as well."""
    return runners.strip_prefixes(runner)


def harness_variables(runner, prefix=None):
    """The variables with the runner's prefix that the harness itself sets (specification 5.1)."""
    _profile, prefix = _need_source(runner, prefix)
    return tuple("%s_%s" % (prefix, suffix) for suffix in _HARNESS_SUFFIXES)


def forbidden_variables(runner, prefix=None):
    """Variables of this runner that change the conditions and may be set only by the preset itself."""
    profile, prefix = _need_source(runner, prefix)
    return tuple("%s_%s" % (prefix, suffix) for suffix in _FORBIDDEN[profile])


def environment_findings(preset, runner, env, prefix=None):
    """[(level, text)] for an environment block: level is "fail" or "warn".

    `env` may be the variables the harness set (the `env` of run.json) or a whole process
    environment. fail: a preset variable is missing or has another value, or a variable that
    changes the conditions is set. warn: any other variable with a runner's prefix, which
    the preset does not name.
    """
    profile, prefix = _need_source(runner, prefix)
    own_prefix = prefix + "_"
    wanted = runner_env(preset, runner, prefix)
    allowed = set(harness_variables(runner, prefix)) | set(wanted)
    forbidden = set(forbidden_variables(runner, prefix))
    findings = []
    for name, value in sorted(wanted.items()):
        if name not in env:
            findings.append(("fail", "%s is not set (the preset gives %s)" % (name, value)))
        elif str(env[name]) != value:
            findings.append(("fail", "%s is %s but the preset gives %s" % (name, env[name], value)))
    family = tuple(dict.fromkeys(tuple(p + "_" for p in PREFIXES.values()) + (own_prefix, "KELVAROQ_", "VICTORY_",
                                                                                "VKD3D_")))
    for name in sorted(env):
        if name in allowed or not name.startswith(family):
            continue
        if name in forbidden:
            findings.append(("fail", "%s is set (%s): it changes the conditions and the preset does not name it"
                             % (name, env[name])))
        elif name.startswith(own_prefix):
            findings.append(("warn", "%s is set (%s): the preset does not name it" % (name, env[name])))
        elif profile == "kovak" and name.startswith("LARP_"):
            findings.append(("fail", "%s is set (%s): Kovak reads LARP_ names as its own" % (name, env[name])))
        else:
            findings.append(("warn", "%s is set (%s): it belongs to another runner" % (name, env[name])))
    return findings


def check_environment(preset, runner, env, prefix=None):
    """The problems of an environment block for this preset and runner, in words; empty when it is right."""
    return [text for _level, text in environment_findings(preset, runner, env, prefix)]
