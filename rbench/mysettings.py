# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r""""Use my settings": a preset made from the graphics settings of a runner's main save (playthrough.py).

The user sets the graphics in the runner's own menu while playing; the runner keeps them in the main save's
settings.ini. A job with settings_from: <runner id> gives those settings to every runner it benchmarks:

- rbench's own preset lies underneath: a with DLSS, b with any other upscaler. Runners differ in the defaults it
  pins, so an option the user left alone keeps the preset's value and is the same in every runner.
- FIXED options stay as the benchmark needs them, whatever the user has (a generated frame, another frame-rate cap or
  another picture format would make the figures mean something else).
- The preset is stored as <data root>\presets\mine-<7 digits of its content hash>.json, so the same settings always
  have the same name, and a run records the whole of it (run.json preset.definition). Playing on afterwards changes
  neither a running job nor an old result.

Only settings.ini is read. What is set in the game's own graphics menu goes to a file of the title's own; whether
every runner reads that one alike is not known, so it is not used.
"""
import copy
import json
import os

from . import playthrough, presets, runners, runone, settings_ini

FIXED = ("display_mode", "frame_rate", "desired_fps", "sync_interval", "hdr", "frame_generation", "frame_generator",
         "frame_warp", "frame_warp_reach", "ray_reconstruction", "first_person", "first_person_fov", "panel_scale")
_known = {}                             # (exe path, size, mtime) -> the option keys its bytes name


class NoSettings(Exception):
    """There is nothing to make a preset from; the text says why and what to do."""


def read(path):
    """{key: value} of the options a settings.ini sets to something else than default. What the option table does not
    have, or a value the option does not take, is left out."""
    table = settings_ini.options()
    found = {}
    with open(path, "r", encoding="utf-8-sig", errors="replace") as handle:
        for line in handle:
            line = line.split(";", 1)[0].split("#", 1)[0].strip()
            key, equals, value = (part.strip() for part in line.partition("="))
            if not equals or key not in table or key in settings_ini.LAUNCH_ONLY or value.lower() == "default":
                continue
            value = table[key].canonical(value)
            if value is not None:
                found[key] = value
    return found


def settings_file(cfg, runner_id):
    return os.path.join(playthrough.data_dir(cfg, runner_id), settings_ini.TITLE_FOLDER, settings_ini.FILE_NAME)


def available(cfg):
    """The runners whose main save has settings to use: [{"runner", "count"}]."""
    found = []
    for runner_id in runners.runner_ids(cfg):
        try:
            count = len([key for key in read(settings_file(cfg, runner_id)) if key not in FIXED])
        except (OSError, playthrough.PlaythroughError):
            continue
        if count:
            found.append({"runner": runner_id, "count": count})
    return found


def build(own, fallback):
    """(preset, kept) from the user's options: the preset with their values, and the FIXED ones they had otherwise,
    {key: the benchmark's value}. fallback: rbench's preset when the user chose no upscaler."""
    upscaler = own.get("upscaler")
    base = presets.load_preset(fallback if upscaler is None else "a" if upscaler == "dlss" else "b")
    preset = {key: copy.deepcopy(base[key]) for key in ("console", "settings", "env", "expect")}
    settings, expect = preset["settings"], preset["expect"]
    kept = {key: settings.get(key, "default") for key in own if key in FIXED and own[key] != settings.get(key)
            and not (key not in settings and own[key] == "off")}
    settings.update((key, value) for key, value in own.items() if key not in FIXED)
    upscaler = settings["upscaler"]
    if upscaler == "off":
        settings.pop("upscaler_mode", None)
    else:
        settings.setdefault("upscaler_mode", "quality")
    mode = settings.get("upscaler_mode")
    # The render size is proven only for DLSS Quality; the runners round the other modes to sizes not checked yet.
    expect.update(upscaler=upscaler, upscaler_mode=mode, reflex=settings["reflex"],
                  render=expect["render"] if (upscaler, mode) == ("dlss", "quality") else None)
    pins = expect["title_settings"]
    pins.update((key, settings[key]) for key in list(pins) + ["taa"] if key in settings)
    content = presets.content_sha256(preset)
    preset["name"] = presets.OWN_PREFIX + content[:7]
    return preset, kept


def _title(preset, display_name, count):
    upscaler = settings_ini.printed_value(None, "upscaler", preset["settings"]["upscaler"])
    mode = preset["settings"].get("upscaler_mode")
    return "your settings from %s: 4K output, %s%s, %d option%s of your own" % (
        display_name, {"dlss": "DLSS", "fsr": "FSR", "xess": "XeSS"}.get(upscaler, upscaler),
        " " + mode if mode else "", count, "" if count == 1 else "s")


def make(cfg, runner_id, fallback):
    """The preset of a runner's main save, stored under its name. Returns {"name", "own": {key: value}, "kept":
    {key: value}, "from": runner id}. Raises NoSettings."""
    try:
        definition = runners.resolve(cfg, runner_id, None)
        own = read(settings_file(cfg, runner_id))
    except KeyError as error:
        raise NoSettings(str(error.args[0] if error.args else error))
    except (OSError, playthrough.PlaythroughError):
        raise NoSettings("there are no settings of yours for %s yet: press Play on the Runners page, set the graphics "
                         "in the runner's menu, and quit" % runner_id)
    mine = {key: value for key, value in own.items() if key not in FIXED}
    if not mine:
        raise NoSettings("every graphics setting of %s is still at its default: press Play on the Runners page and "
                         "set them in the runner's menu first" % definition.display_name)
    preset, kept = build(own, fallback)
    preset.update(title=_title(preset, definition.display_name, len(mine)),
                  notes=["Made by rbench from the settings of a main save."])
    presets.validate(preset, preset["name"])
    presets.store_own(cfg, preset)
    return {"name": preset["name"], "own": mine, "kept": kept, "from": runner_id}


def _known_keys(cfg, definition):
    """The option keys a build's program knows, or None. The file is read once."""
    from . import library
    if definition.kind != "library":
        return None
    path = os.path.join(library.payload_dir(cfg, definition.name, definition.build_key), definition.exe_name)
    try:
        info = os.stat(path)
    except OSError:
        return None
    key = (path, info.st_size, info.st_mtime_ns)
    if key not in _known:
        _known[key] = settings_ini.known_keys_of_exe(path, list(settings_ini.options()))
    return _known[key]


def missing(cfg, definition, preset):
    """The preset's settings this runner build will not get: its program does not know them, or it refused them in an
    earlier run and has no variable for them."""
    from . import library
    wanted = settings_ini.runner_settings(preset, definition)
    known = _known_keys(cfg, definition)
    refused = runone._refused_settings(cfg, definition)
    gone = {key for key in wanted if known is not None and key not in known}
    if refused:
        exe = os.path.join(library.payload_dir(cfg, definition.name, definition.build_key), definition.exe_name) \
            if definition.kind == "library" else None
        instead = settings_ini.variables_instead(preset, definition, definition.prefix, refused, exe)
        table = settings_ini.options()
        gone |= {key for key in wanted if key in refused
                 and "%s_%s" % (definition.prefix, table[key].env) not in instead}
    return sorted(gone)
