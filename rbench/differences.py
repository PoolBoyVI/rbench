# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""What the runners of a job will not have in common, said before it starts (jobs.plan `differences`).

- settings: options of the preset that a runner does not take (mysettings.missing).
- streamline: some of the runners load NVIDIA's Streamline layer and some do not.
- rain: for a rainy flight, a runner whose program has no switch for falling rain, or a preset that switches it off.
- weather: a runner let the game change the route's weather in its newest flight, and others did not. A flight made
  before rbench switched a runner's own weather changes off (weather.py) says nothing about the next one.

The witness is the newest run of the same build whose checks answer the question; for Streamline, without such a run,
what the program's own log texts say it does while frame generation is off. What nobody can tell is not said: a missing
line here is no promise, the checks after the run decide.
"""
import json
import os

from . import library, mysettings, paths, runners, settings_ini, streamline, weather

LOOKBACK = 200                          # run folders looked at
LEAVES_OUT = ("Streamline: not loaded, frame generation is off", "Streamline skipped at startup (FG is off")
LOADS = "Streamline: on;"


def _statuses(cfg, definitions, always):
    """{(runner, build): {"streamline": bool, "asked": bool, "weather": bool or None}} from the newest runs that tell.
    streamline: the layer was in use (asked: with the runner's switch set); weather: it changed (None: it did, but
    the next flight will have the runner's switch set, which that one had not)."""
    need = {"weather", "streamline"} | ({"asked"} if always else set())
    wanted = {(definition.name, definition.build_key): {} for definition in definitions}
    by_key = {(definition.name, definition.build_key): definition for definition in definitions}
    root = paths.runs_dir(cfg)
    try:
        names = sorted(os.listdir(root), reverse=True)[:LOOKBACK]
    except OSError:
        return wanted
    for name in names:
        if all(need <= set(found) for found in wanted.values()):
            break
        try:
            with open(os.path.join(root, name, "run.json"), "r", encoding="utf-8") as handle:
                run = json.load(handle)
            key = (run["runner"]["name"], run["build"]["key"])
            found = wanted.get(key)
            if found is None or need <= set(found):
                continue
            with open(os.path.join(root, name, "checks.json"), "r", encoding="utf-8") as handle:
                status = {check["id"]: check["status"] for check in json.load(handle)["checks"]}
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if status.get("run.weather") in ("pass", "warn") and "weather" not in found:
            changed = status["run.weather"] == "warn"
            if changed and not weather.variables_of_run(run) \
                    and weather.switches(_program(cfg, by_key[key]), by_key[key].prefix):
                changed = None
            found["weather"] = changed
        if status.get("conditions.streamline") in ("pass", "warn"):
            # The runner's own way and the asked-for one are two different answers.
            way = "asked" if streamline.variables_of_run(run) else "streamline"
            found.setdefault(way, status["conditions.streamline"] == "pass")
    return wanted


def _program(cfg, definition):
    if definition.kind != "library":
        return None
    return os.path.join(library.payload_dir(cfg, definition.name, definition.build_key), definition.exe_name)


def loads_streamline(cfg, definition, seen, always, nvidia):
    """Whether the next run of this build will use the layer: True, False, or None when nobody can tell."""
    program = _program(cfg, definition)
    if always and streamline.always_variables(program, definition.prefix):
        return seen.get("asked", True if nvidia else None)
    if "streamline" in seen:
        return seen["streamline"]
    texts = settings_ini.strings_in_exe(program, LEAVES_OUT + (LOADS,)) if program and nvidia else None
    if not texts:
        return None
    return False if texts.intersection(LEAVES_OUT) else True


def _words(names):
    return names[0] if len(names) == 1 else "%s and %s" % (", ".join(names[:-1]), names[-1])


def _rain(cfg, once, label, preset):
    """The differences of a rainy flight. Only the runner's own fix draws the drops (weather.py); a runner that is no
    program of the library (practice mode) says nothing."""
    if str(settings_ini.runner_settings(preset, settings_ini.PROFILE).get("rain_fix")) == "off":
        return [{"id": "rain", "runners": [], "text": "Your settings switch falling rain off",
                 "detail": "The flight will have a rainy sky but few or no drops. Set the rain fix to on in the "
                           "runner's menu, or use one of rbench's own presets."}]
    dry = [label[key] for key, item in once.items() if _program(cfg, item)
           and not any(name.endswith("_" + weather.RAIN_SWITCH)
                       for name in weather.switches(_program(cfg, item), item.prefix, "rain"))]
    return [{"id": "rain", "runners": dry,
             "text": "%s may show a rainy sky without falling rain" % _words(dry),
             "detail": "The game leaves most drops out by itself. rbench switches them on in the runners that can draw "
                       "them, and found no such switch here. These runs are not ranked against runs with the "
                       "switch on."}] if dry else []


def of_job(cfg, definitions, preset, own_preset=False, always=False, nvidia=False, flight_weather=None):
    """[{"id", "text", "detail", ...}] for the builds of a job, each once."""
    once = {(item.name, item.build_key): item for item in definitions}
    twice = {name for name in (key[0] for key in once) if sum(key[0] == name for key in once) > 1}
    label = {key: "%s (%s)" % (item.display_name, runners.build_label(item)) if key[0] in twice else item.display_name
             for key, item in once.items()}
    seen = _statuses(cfg, once.values(), always)
    found = []
    for key, item in once.items():
        keys = mysettings.missing(cfg, item, preset)
        if not keys:
            continue
        them = "it" if len(keys) == 1 else "them"
        found.append({
            "id": "settings", "runner": item.name, "build": item.build_key, "settings": keys,
            "text": "%s does not take %s" % (label[key], "one of the settings" if len(keys) == 1
                                             else "%d of the settings" % len(keys)),
            "detail": "Left out for it: %s. %s" % (
                ", ".join(name.replace("_", " ") for name in keys),
                "Its runs will not be ranked against runs that had %s." % them if own_preset else
                "It keeps its own value there, so it may not draw quite the same picture as the others.")})
    if flight_weather in weather.WET:
        found += _rain(cfg, once, label, preset)
    if len(once) < 2:
        return found
    loads = {key: loads_streamline(cfg, item, seen[key], always, nvidia) for key, item in once.items()}
    with_it = [label[key] for key, value in loads.items() if value is True]
    without = [label[key] for key, value in loads.items() if value is False]
    if with_it and without:
        can = [label[key] for key, item in once.items() if loads[key] is False
               and streamline.always_variables(_program(cfg, item), item.prefix)] if not always else []
        found.append({
            "id": "streamline", "with": with_it, "without": without,
            "text": "Not all of them load NVIDIA's Streamline layer",
            "detail": "With it: %s. Without it: %s. The layer can cost a little speed, so be careful with a small "
                      "lead.%s" % (_words(with_it), _words(without),
                                   " %s can load it too: Advanced, Streamline." % _words(can) if can else "")})
    changed = [label[key] for key in once if seen[key].get("weather") is True]
    if changed and len(changed) < len(once):
        found.append({
            "id": "weather", "runners": changed,
            "text": "%s let the weather change in %s last flight" % (_words(changed),
                                                                      "its" if len(changed) == 1 else "their"),
            "detail": "If that happens again, those runs will not be ranked against runs that kept the route's "
                      "weather."})
    return found
