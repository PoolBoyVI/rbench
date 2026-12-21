# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""Presets: the rendering conditions of a run, stated once, and how each runner is put into them.

A preset is presets\<name>.json. Its `notes` list documents every key in plain sentences.
This module loads and validates the file, gives the environment variables a runner needs
for it, and knows which variables must not be set at all.

Every runner gets the same from a preset; only the prefix of its environment variables is its
own. A `runner` argument is a RunnerDef (its prefix is used), or anything else together with
`prefix=`. A preset may hold one block `runners.larp-generic`, laid over its own keys.

What the harness has to do with a preset for a runner of the family:

1. write settings.ini with settings_ini.write_settings(preset, runner, path);
2. add runner_env(preset, runner) to the runner's environment;
3. set nothing else that starts with the runner's prefix except the folders of
   harness_variables(runner). check_environment(preset, runner, env) answers with the
   problems of an environment block, and the checks run it on the `env` of run.json.

Why "nothing else" matters as much as the values: the runners take an environment variable
over the file for every option that has one, and runners of the family hash every unknown
PREFIX_* name into the identity of their pipeline cache, so a stray variable silently changes
the conditions or makes the start cold.
"""
import hashlib
import json
import os
import re

from rbench import paths, runners, settings_ini

PROFILE = settings_ini.PROFILE
# Prefixes rbench knows besides a runner's own (the practice runners'): a variable with one of them in a runner's
# environment belongs to another runner.
OTHER_PREFIXES = tuple(runners.PRACTICE_PREFIXES.values())
CONSOLES = ("series-x", "series-s")
# The preset a job uses when the settings name none (defaults.preset null): a (DLSS) on NVIDIA cards, b elsewhere.
DEFAULT_PRESET = {"nvidia": "a"}
FALLBACK_PRESET = "b"

_HARNESS_SUFFIXES = ("DATA_DIR", "CACHE_DIR", "SHADER_REPLACE", "DLSS_PATH", "STREAMLINE_DIR", "INPUT_SCRIPT")
_FORBIDDEN = runners.FORBIDDEN_SUFFIXES

OWN_PREFIX = "mine-"            # presets made from the user's settings (mysettings.py), in paths.own_presets_dir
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


# What makes two runs' presets the same conditions is the run-relevant content, not the bytes of the file: a reworded
# note or title must not stop a run from ranking against the next one. content_sha256 is the SHA-256 of the preset
# as canonical JSON (keys sorted, no spaces, UTF-8) without its title and without every `notes` list.
CONTENT_LEFT_OUT = ("title", "notes")
RECORD_KEYS = ("sha256", "content_sha256")
# The preset files of earlier releases (file SHA-256 -> (name, content_sha256)). A run of rbench 0.1.0 (main) or of
# the app branch before content_sha256 records only the file's hash; this table says which content it ran with.
# Each of these files sets for the runners what today's file sets.
PREVIOUS_FILES = {
    "6fafc9e66dc29ee38b83675682c56b4be686be677eeda81bb59ef7eeeb147f45":
        ("a", "b4654bcbabd244fbe269bf43ae0bae4444903c9708444752ea1b3680252f0f14"),
    "14d72390549f8efbb346ab188239cfafed9194e5c734111514a345f026f4e610":
        ("b", "87d2f09579b9392282820f5c440ed09d24625b19c2dc35fcc658768416e08ce6"),
    "12dcfb03657e6a554eb1610ab0dc262f9ddf4b9e406ac0bb81ede5278738542b":
        ("a-taa1", "11c84a79ec82f514465d7962f8eac1801d1ff886a1398cb672365bba8641df83"),
    "e74056a80859e1b647e37f6c6bb4366c58f9798b09dfc117f2257d75a1663944":
        ("a", "b4654bcbabd244fbe269bf43ae0bae4444903c9708444752ea1b3680252f0f14"),
    "c1a64fd4a9067547131e8d987ad30db35c9182329e64366353e2d8c0f5013886":
        ("b", "87d2f09579b9392282820f5c440ed09d24625b19c2dc35fcc658768416e08ce6"),
    "605fad940cce432afe45979e7dde05e6fb6b60f28d8a274109980a42d5abfa46":
        ("a-taa1", "11c84a79ec82f514465d7962f8eac1801d1ff886a1398cb672365bba8641df83"),
}


def _run_relevant(value, top=True):
    if isinstance(value, dict):
        return {key: _run_relevant(item, False) for key, item in value.items()
                if key != "notes" and not (top and key in CONTENT_LEFT_OUT + RECORD_KEYS)}
    if isinstance(value, list):
        return [_run_relevant(item, False) for item in value]
    return value


def content_sha256(preset):
    """The SHA-256 of what a preset sets (everything but its title and notes), the same for every wording."""
    text = json.dumps(_run_relevant(preset), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# The content hashes the presets had while their per-runner blocks were keyed by other names (two renames), while they
# held a block that no runner reads any more, and while they held blocks for single runners: what they set for the
# runners is what today's presets set, so a run recorded with one of them ranks with today's runs.
EARLIER_CONTENT = {
    "6530063e976f955ebdf79e1e185a64316055d2cab1b0fb0be2d3ed618cd88a28":
        "b4654bcbabd244fbe269bf43ae0bae4444903c9708444752ea1b3680252f0f14",
    "9102d16b509f94eb21cc94326a103c752c43f655dab3c0fa0eb6ee7ece21088c":
        "b4654bcbabd244fbe269bf43ae0bae4444903c9708444752ea1b3680252f0f14",
    "2e71ba97bd36e2d584b2afc7df39dd37656b5761e129c2b72a7ad4798cdfdbf9":
        "87d2f09579b9392282820f5c440ed09d24625b19c2dc35fcc658768416e08ce6",
    "187a5659dafb3c8d4e48bc6b8132cd3113f2ae85304056c47682f24c24291d22":
        "87d2f09579b9392282820f5c440ed09d24625b19c2dc35fcc658768416e08ce6",
    "adbbe19f11e5d6673d1dafb0df308e516abb5c1bfdbea125f79f85fb59f3db02":
        "11c84a79ec82f514465d7962f8eac1801d1ff886a1398cb672365bba8641df83",
    "acf41473d37e9fb5232ea98d2e848aea1d401d3bfd925b9e18b66958c069a204":
        "11c84a79ec82f514465d7962f8eac1801d1ff886a1398cb672365bba8641df83",
    "d0c0d1206323ebe15f1d1e755127cd858d16b25223d01348534dc668bc027dca":
        "b4654bcbabd244fbe269bf43ae0bae4444903c9708444752ea1b3680252f0f14",
    "b973e3e689019418edc0efdb3da3afbff595b717a8c80d311e114c5c9f7ed019":
        "87d2f09579b9392282820f5c440ed09d24625b19c2dc35fcc658768416e08ce6",
    "fd94d296b1eb942daa8eedc3f51bb3549c23167d8f8285cb6928642403b3c082":
        "11c84a79ec82f514465d7962f8eac1801d1ff886a1398cb672365bba8641df83",
    "4aa59d4d997d833871977ea6a1effe5660a97cb1b57c68781fde5084cd748e50":
        "b4654bcbabd244fbe269bf43ae0bae4444903c9708444752ea1b3680252f0f14",
    "f5422972fc6040d7a684c74b21d45838fa4f0c26effbdd25c9f841a0b75598ae":
        "87d2f09579b9392282820f5c440ed09d24625b19c2dc35fcc658768416e08ce6",
    "152b5b2ed8f363f90838bba5b4ea1894183c91bd7021b7ddab6237d66a8c4036":
        "11c84a79ec82f514465d7962f8eac1801d1ff886a1398cb672365bba8641df83",
}


def recorded_content(record, current=None):
    """The content_sha256 a run's preset block (run.json `preset`) ran with, or None when it cannot be known.

    record holds name, sha256 and, from this release on, content_sha256. An older record is matched by its file
    hash: a preset file of an earlier release (PREVIOUS_FILES) or the file as it is now (current, a loaded preset).
    """
    record = record if isinstance(record, dict) else {}
    content = record.get("content_sha256")
    if isinstance(content, str) and content:
        return EARLIER_CONTENT.get(content.lower(), content.lower())
    digest = str(record.get("sha256") or "").lower()
    if not digest:
        return None
    previous = PREVIOUS_FILES.get(digest)
    if previous is not None and previous[0] == record.get("name"):
        return previous[1]
    if isinstance(current, dict) and str(current.get("sha256") or "").lower() == digest:
        return current.get("content_sha256") or content_sha256(current)
    return None


def load_own(cfg, name):
    """load_preset for a job or a run: a name that starts with OWN_PREFIX is a preset of the user's own."""
    return load_preset(name, paths.own_presets_dir(cfg)) if str(name).startswith(OWN_PREFIX) else load_preset(name)


def store_own(cfg, preset):
    """Write a preset of the user's own under its name; one that is there with the same content stays."""
    folder = paths.own_presets_dir(cfg)
    path = os.path.join(folder, preset["name"] + ".json")
    try:
        if load_own(cfg, preset["name"])["content_sha256"] == content_sha256(preset):
            return
    except PresetError:
        pass
    os.makedirs(folder, exist_ok=True)
    with open(path + ".part", "w", encoding="utf-8", newline="\n") as handle:
        json.dump(preset, handle, indent=1)
    os.replace(path + ".part", path)


def of_run(record):
    """The preset of a run's `preset` block (run.json): the whole one it recorded (a preset of the user's own, which
    may be gone from this PC or never have been on it), else the file of that name."""
    record = record if isinstance(record, dict) else {}
    whole = record.get("definition")
    if not isinstance(whole, dict):
        return load_preset(record.get("name"))
    validate(whole, record.get("name"))
    content = content_sha256(whole)
    if content != record.get("content_sha256"):
        raise PresetError("the preset recorded in run.json is not the one the run was made with")
    return dict(whole, sha256=record.get("sha256"), content_sha256=content)


def load_preset(name, folder=None):
    """The preset presets\\<name>.json as a dict, validated, with the file's `sha256` and the `content_sha256` of
    what it sets (content_sha256()) added. folder: another folder than rbench's own presets."""
    if not isinstance(name, str) or not _NAME.match(name):
        raise PresetError("%r is not a preset name (lower-case letters, digits, - and _)" % (name,))
    path = os.path.join(folder or presets_dir(), name + ".json")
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
    preset["content_sha256"] = content_sha256(preset)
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
        if runner != PROFILE:
            problems.append("`runners.%s`: the only block here is `runners.%s`" % (runner, PROFILE))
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
    if problems:
        raise PresetError("preset %s: %s" % (name or preset.get("name") or "?", "; ".join(problems)))
    try:
        settings_ini.runner_settings(preset, PROFILE)
        _suffix_env(preset, PROFILE, "LARP")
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
    checked = [("expect", expect)]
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


def _prefix(runner, prefix=None):
    """The environment prefix of a runner: the one given, else a RunnerDef's own."""
    prefix = prefix or getattr(runner, "prefix", None)
    if not prefix:
        raise PresetError("a runner needs its environment prefix")
    return prefix


def _block(preset):
    return settings_ini.preset_block(preset)


def _suffix_env(preset, runner, prefix=None):
    prefix = _prefix(runner, prefix)
    own = _block(preset)
    merged = {}
    for name, value in (preset.get("env") or {}).items():
        merged[name] = value
    for name in own.get("env_remove") or []:
        merged.pop(name, None)
    for name, value in (own.get("env") or {}).items():
        merged[name] = value
    family = tuple(p + "_" for p in OTHER_PREFIXES + (prefix,))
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
    """The preset's variables for a runner, with full names under its own prefix: {"LARP_RESOLUTION":
    "3840x2160", ...}, or {"TEQUILA_RESOLUTION": ...}."""
    prefix = _prefix(runner, prefix)
    return {"%s_%s" % (prefix, name): value for name, value in _suffix_env(preset, runner, prefix).items()}


def runner_expect(preset, runner, prefix=None):
    """What the checks expect for a runner: the preset's `expect` with the differences of its
    `runners.larp-generic` block."""
    expect = dict(preset.get("expect") or {})
    own = _block(preset).get("expect") or {}
    expect.update(own)
    return expect


def forbidden_prefixes(runner=None):
    """Prefixes of inherited variables that must not reach a runner (specification 5.1, point 1); with a runner,
    its own prefix as well."""
    return runners.strip_prefixes(runner)


def harness_variables(runner, prefix=None):
    """The variables with the runner's prefix that the harness itself sets (specification 5.1)."""
    prefix = _prefix(runner, prefix)
    return tuple("%s_%s" % (prefix, suffix) for suffix in _HARNESS_SUFFIXES)


def forbidden_variables(runner, prefix=None):
    """Variables of this runner that change the conditions and may be set only by the preset itself."""
    prefix = _prefix(runner, prefix)
    return tuple("%s_%s" % (prefix, suffix) for suffix in _FORBIDDEN)


def environment_findings(preset, runner, env, prefix=None, instead=None):
    """[(level, text)] for an environment block: level is "fail" or "warn".

    `env` may be the variables the harness set (the `env` of run.json) or a whole process
    environment. fail: a preset variable is missing or has another value, or a variable that
    changes the conditions is set. warn: any other variable with a runner's prefix, which
    the preset does not name. instead: {variable: value} of preset settings given as variables
    because the runner does not take them in its settings file (run.json settings_generic).
    """
    prefix = _prefix(runner, prefix)
    own_prefix = prefix + "_"
    wanted = dict(runner_env(preset, runner, prefix), **(instead or {}))
    allowed = set(harness_variables(runner, prefix)) | set(wanted)
    forbidden = set(forbidden_variables(runner, prefix))
    findings = []
    for name, value in sorted(wanted.items()):
        if name not in env:
            findings.append(("fail", "%s is not set (the preset gives %s)" % (name, value)))
        elif str(env[name]) != value:
            findings.append(("fail", "%s is %s but the preset gives %s" % (name, env[name], value)))
    family = tuple(dict.fromkeys(tuple(p + "_" for p in OTHER_PREFIXES) + (own_prefix, "VICTORY_", "VKD3D_")))
    for name in sorted(env):
        if name in allowed or not name.startswith(family):
            continue
        if name in forbidden:
            findings.append(("fail", "%s is set (%s): it changes the conditions and the preset does not name it"
                             % (name, env[name])))
        elif name.startswith(own_prefix):
            findings.append(("warn", "%s is set (%s): the preset does not name it" % (name, env[name])))
        else:
            findings.append(("warn", "%s is set (%s): it belongs to another runner" % (name, env[name])))
    return findings


def check_environment(preset, runner, env, prefix=None):
    """The problems of an environment block for this preset and runner, in words; empty when it is right."""
    return [text for _level, text in environment_findings(preset, runner, env, prefix)]
