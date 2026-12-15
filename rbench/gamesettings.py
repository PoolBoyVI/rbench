r"""The title's own settings of a run, read from the run's files, and their comparison between runs.

The runners set only the options a preset names (settings.ini, conditions.settings proves
them). Every other option of the title keeps the value of the title's own settings
profile, and the live tests of 2026-12-14 found those values different between runs:
Kelvaroq's benchmark ran with grassLod 0.8, vehicleHDCount 0 and manualMipBias -1.5 where
a fresh profile in vodka and Kovak had 1.0, 2 and 0 (notes\live-smoke.md). This module
reads what a run's files say about those values. Which of them the presets pin, and to
what, is decided by the research in notes\title-settings.md, not here.

Two sources, both optional:

- The title's own file storage\settings\settings.xml in the run's data folder
  (<run>\data\7952987A\...; for Kelvaroq <run>\kelvaroq\data\7952987A\... when its adapter
  imports it). The title writes it when it saves its settings; with the settings profile
  container copied into the data folder it may write none at all (fourth smoke run). Its
  fields are named by their path, "advancedGraphics/grassLod"; a size is "3840x2160", a
  rate "60/1".
- The runner's log. yotikz v2.7 prints every option as the title had it at its first
  settings apply (`settings       the title's own values at its first apply: ...` and
  continuation lines; crates\yotikz-hle\src\settings.rs:594-633). vodka v0.7.4 and Kovak
  v1.1.0 print only the options they put in, each with the title's value it replaced
  (`settings       the title's first settings apply: ours put in: frame_rate 60 (the
  title's 30)`; vodka crates\larp-hle\src\settings.rs:905-972, Kovak
  engine\services\src\settings.rs:880-900). All three print `frame rate     the title's
  settings held a cap of 30 frames a second: made 60 (P_FRAME_RATE)` when the frame rate
  came from the environment. The log names options by the runners' keys ("grass_lod").

The two naming schemes differ ("grass_lod" against "advancedGraphics/grassLod") and so do
the value spellings ("on" against "true", "high" against a number). normal_key and
normal_value make the obvious matches (case, underscores, on/true, 1/1.000000); XML_KEYS
maps the 50 fields of settings.xml that a runner option sets (notes\title-settings.md
section 2).

What the research established, and what the checks below rest on (title-settings.md):

- At its first settings apply the title holds its start values for the console it was started
  as (SERIES_X; Series S differs in SERIES_S_DIFFERENT), never a file's values. VERIFIED.
- A runner writes every option its settings.ini sets into every block the title applies, the
  first one included. VERIFIED in the three source runners' code; INFERRED for Kelvaroq.
- Later, very probably, the title reads storage\settings\settings.xml and applies it. INFERRED;
  whether it takes a file written on another console is not known. The settings-file experiment
  of docs\first-runs.md settles both; its answers go into TITLE_APPLIES_SETTINGS_XML and
  TITLE_TAKES_OTHER_CONSOLE_XML below. A source runner's data folder therefore holds no
  settings.xml, and Kelvaroq's launcher puts its profile's file into every Kelvaroq run.

The checks (checks_api adds them to checks.json):

- title.settings          the pins of expect.title_settings, as the runner put them in
                          (runner.log; Kelvaroq: its session.log, imported by the adapter).
- title.console_preset    the title's own start values equal its Series X values.
- title.settings_file     the settings.xml a run's title could load holds the Series X value
                          in every field that has a runner option and is not pinned.
- title.file_applied      Kelvaroq only, when its data folder held a settings.xml: what would
                          change if the title applied it; `unknown` until the settings-file
                          experiment has answered (TITLE_APPLIES_SETTINGS_XML).
- title.profile_container the settings profile container was in place, was rbench's copy,
                          and was not rewritten during the run.
"""
import hashlib
import json
import os
import re
import xml.etree.ElementTree as ElementTree

from rbench import logcheck

TITLE_FOLDER = "7952987A"
XML_PARTS = ("data", TITLE_FOLDER, "storage", "settings", "settings.xml")
SKIPPED_FIELDS = ("versionMajor", "versionMinor")

RX_OWN_HEAD = re.compile(r"^settings\s+the title's own values at its first apply:(.*)$")
RX_CONTINUATION = re.compile(r"^\s{4,}(\S.*)$")
RX_FIRST_APPLY = re.compile(r"^settings\s+the title's first settings apply: (.*)$")
RX_PUT_IN = re.compile(r"^(\w+) (.+?)(?: \(the title's (.*)\))?$")
# Answers of the settings-file experiment (docs\first-runs.md), which needs the game: does the title apply a
# storage\settings\settings.xml after its first settings apply (part 1), and does it take a file written on another
# console (part 2)? None: not known yet. Enter False or True here once the experiment has answered.
TITLE_APPLIES_SETTINGS_XML = None
TITLE_TAKES_OTHER_CONSOLE_XML = None
RX_TEMPORAL_AA = re.compile(r"title temporal AA requested=([0-9.]+) effective=([0-9.]+)")
RX_ANSI = re.compile(r"\x1b\[[0-9;]*m")
RX_HELD_CAP = re.compile(
    r"^frame rate\s+the title's settings held a cap of (\d+) frames a second: made (\d+) \((\w+)\)")


# The title's own start values on Series X ("boot preset"): every option of the runners' tables that
# the title holds, as yotikz v2.7 logs them at its first settings apply (smoke run of 2026-12-14) and
# as Kelvaroq records them (capabilities.json title_own; console-values.json series-x): the same 90
# values (notes\title-settings.md sections 3.1 and 4).
SERIES_X = {
    "resolution": "3840x2160", "frame_rate": "30", "scaling_mode": "1/1", "taa": "2", "motion_blur": "on",
    "motion_blur_limit": "16", "motion_blur_scale": "1", "gamma": "15", "sync_interval": "2", "desired_fps": "30",
    "directional_shadow_quality": "high", "global_illumination_quality": "medium", "graphics_quality_preset": "0",
    "lighting_quality": "medium", "local_shadow_quality": "high", "mirror_quality": "high",
    "particle_quality": "medium", "reflection_quality": "low", "subsurface_scatter_quality": "medium",
    "tessellation": "high", "texture_quality": "high", "volumetrics_quality": "4", "water_quality": "4",
    "async_compute_enabled": "on", "alpha_transmission": "high", "bvh_quality": "high",
    "damage_models_enabled": "on", "decal_quality": "high", "decoration_resolution_shift": "0",
    "deepsurface_quality": "high", "directional_screen_space_shadow_quality": "0", "fur_display_quality": "medium",
    "grass_lod": "1", "hair_gpu_memory_budget": "high", "hair_simulation_quality": "high", "lod_scale": "1",
    "tex_lod_scale_global": "1", "tex_lod_scale_mat_high": "0.25", "tex_lod_scale_mat_med": "0.5",
    "tex_lod_scale_mat_low": "1", "tex_lod_scale_buildings": "1", "tex_lod_scale_objects": "1",
    "tex_lod_scale_hd": "1", "tex_lod_scale_orphan_hd": "1", "tex_lod_scale_lod": "2", "tex_lod_scale_slod1": "4",
    "tex_lod_scale_slod2": "8", "tex_lod_scale_slod3": "16", "tex_lod_scale_slod4": "32",
    "small_cull_threshold": "1", "max_tex_upgrades_per_frame": "5", "texture_streaming_quality": "medium",
    "lens_flares_screen_res_div_exponent": "2", "ped_max_texture_quality": "ultra",
    "ped_prop_max_texture_quality": "ultra", "pom_quality": "medium", "rt_directional_shadows": "low",
    "rt_local_shadows": "low", "rt_lod_light_shadows": "off", "rt_dynamic_shadows": "on",
    "shadow_alpha_shadow_quality": "medium", "shadow_alpha_tinted_shadows": "on", "shadow_grass_shadows": "medium",
    "shadow_long_shadows": "off", "shadow_particle_shadows": "on", "shadow_soft_shadows": "high",
    "sharpen_intensity": "1", "ssro_sample_count": "2", "transfer_queues_enabled": "on", "tree_quality": "medium",
    "tree_tessellation_enabled": "off", "imposter_quality": "medium", "vehicle_lod_bias": "0",
    "vehicle_max_texture_quality": "ultra", "vehicle_hd_count": "2", "volumetrics_lighting_quality": "medium",
    "volumetrics_raymarch_resolution_unclamped": "off", "water_lighting_quality": "high",
    "water_reflection_res_x": "512", "water_reflection_res_y": "256", "water_reflection_ssr": "on",
    "water_simulation_quality": "high", "water_surface_wave_sim_quality": "high",
    "water_tessellation_quality": "low", "weapon_max_texture_quality": "medium",
    "world_height_shadow_quality": "0", "map_msaa": "off", "vrs_enabled": "off", "timecycle_quality": "medium",
    "manual_mip_bias": "0",
}
# Where the title's start values on Series S differ (Kelvaroq's console-values.json, series-s).
SERIES_S_DIFFERENT = {
    "resolution": "1920x1080", "directional_shadow_quality": "medium", "local_shadow_quality": "low",
    "tessellation": "low", "texture_quality": "medium", "bvh_quality": "low", "decoration_resolution_shift": "1",
    "grass_lod": "0.8", "hair_gpu_memory_budget": "low", "hair_simulation_quality": "low",
    "texture_streaming_quality": "low", "shadow_alpha_shadow_quality": "low", "shadow_alpha_tinted_shadows": "off",
    "shadow_grass_shadows": "low", "tree_quality": "low", "imposter_quality": "low",
    "vehicle_max_texture_quality": "medium", "vehicle_hd_count": "0", "volumetrics_lighting_quality": "low",
    "water_simulation_quality": "medium", "water_surface_wave_sim_quality": "medium",
    "weapon_max_texture_quality": "low", "timecycle_quality": "low", "manual_mip_bias": "-1.5",
}
# settings.xml fields that a runner option sets, with the option's key (the same in vodka, Kovak,
# yotikz and Kelvaroq's catalogue; notes\title-settings.md section 2).
XML_KEYS = {
    "graphics/gamma": "gamma", "graphics/desiredFPS": "desired_fps",
    "graphics/graphicsQualityPreset": "graphics_quality_preset",
    "advancedGraphics/asyncComputeEnabled": "async_compute_enabled",
    "advancedGraphics/damageModelsEnabled": "damage_models_enabled",
    "advancedGraphics/decorationResolutionShift": "decoration_resolution_shift",
    "advancedGraphics/directionalScreenSpaceShadowQuality": "directional_screen_space_shadow_quality",
    "advancedGraphics/grassLod": "grass_lod", "advancedGraphics/lodScale": "lod_scale",
    "advancedGraphics/texLodScale_Global": "tex_lod_scale_global",
    "advancedGraphics/texLodScale_Mat_High": "tex_lod_scale_mat_high",
    "advancedGraphics/texLodScale_Mat_Med": "tex_lod_scale_mat_med",
    "advancedGraphics/texLodScale_Mat_Low": "tex_lod_scale_mat_low",
    "advancedGraphics/texLodScale_Buildings": "tex_lod_scale_buildings",
    "advancedGraphics/texLodScale_Objects": "tex_lod_scale_objects",
    "advancedGraphics/texLodScale_HD": "tex_lod_scale_hd",
    "advancedGraphics/texLodScale_OrphanHD": "tex_lod_scale_orphan_hd",
    "advancedGraphics/texLodScale_LOD": "tex_lod_scale_lod",
    "advancedGraphics/texLodScale_SLOD1": "tex_lod_scale_slod1",
    "advancedGraphics/texLodScale_SLOD2": "tex_lod_scale_slod2",
    "advancedGraphics/texLodScale_SLOD3": "tex_lod_scale_slod3",
    "advancedGraphics/texLodScale_SLOD4": "tex_lod_scale_slod4",
    "advancedGraphics/smallCullThreshold": "small_cull_threshold",
    "advancedGraphics/maxTexUpgradesPerFrame": "max_tex_upgrades_per_frame",
    "advancedGraphics/lensFlaresScreenResDivExponent": "lens_flares_screen_res_div_exponent",
    "advancedGraphics/motionBlur": "motion_blur", "advancedGraphics/motionBlurLimit": "motion_blur_limit",
    "advancedGraphics/motionBlurScale": "motion_blur_scale",
    "advancedGraphics/rtLODLightShadows": "rt_lod_light_shadows",
    "advancedGraphics/rtDynamicShadows": "rt_dynamic_shadows",
    "advancedGraphics/shadowAlphaTintedShadows": "shadow_alpha_tinted_shadows",
    "advancedGraphics/shadowLongShadows": "shadow_long_shadows",
    "advancedGraphics/shadowParticleShadows": "shadow_particle_shadows",
    "advancedGraphics/sharpenIntensity": "sharpen_intensity",
    "advancedGraphics/ssroSampleCount": "ssro_sample_count",
    "advancedGraphics/transferQueuesEnabled": "transfer_queues_enabled",
    "advancedGraphics/treeTessellationEnabled": "tree_tessellation_enabled",
    "advancedGraphics/vehicleLodBias": "vehicle_lod_bias", "advancedGraphics/vehicleHDCount": "vehicle_hd_count",
    "advancedGraphics/volumetricsRaymarchResolutionUnclamped": "volumetrics_raymarch_resolution_unclamped",
    "advancedGraphics/waterReflectionResX": "water_reflection_res_x",
    "advancedGraphics/waterReflectionResY": "water_reflection_res_y",
    "advancedGraphics/waterReflectionSSR": "water_reflection_ssr",
    "advancedGraphics/worldHeightShadowQuality": "world_height_shadow_quality",
    "advancedGraphics/mapMSAA": "map_msaa", "advancedGraphics/vrsEnabled": "vrs_enabled",
    "advancedGraphics/manualMipBias": "manual_mip_bias", "video/resolutionFullscreen": "resolution",
    "video/frameRateLimit": "frame_rate", "video/vSync": "sync_interval",
}
# settings.xml fields that no runner can set, with the value of a fresh Series X file. fsrQuality and the
# UI-plane fields are known to differ in Kelvaroq's file; the rest are equal in every file seen so far.
XML_UNKEYED_SERIES_X = {
    "graphics/fsrQuality": "2", "advancedGraphics/fsrSharpen": "0.2", "advancedGraphics/sharpenEnabled": "true",
    "graphics/anisotropicFiltering": "0", "audio/lowFrequencySoundUpdate": "false", "video/uiOverlay": "false",
    "video/uiResolution": "0x0",
}
# Options that follow the preset and are checked by conditions.* (output size, the title's frame rate).
PRESET_KEYS = ("resolution", "frame_rate")
# Options that do not change the work (title-settings.md section 8.2): no reader of them was found, the map
# only, or vSync, which matters only without a frame-rate cap.
IRRELEVANT_KEYS = ("desired_fps", "graphics_quality_preset", "sharpen_intensity", "map_msaa", "sync_interval")
# Options that change the picture but not the work (the brightness): off its value it is a warning, not a fail.
PICTURE_ONLY_KEYS = ("gamma",)
CONSOLE_FIELD = "videoCardDescription"
SESSION_LOGS = ("session.log", "session-previous.log")


class GameSettingsError(ValueError):
    """A settings.xml that cannot be read as the title's settings file."""


def xml_path(run_dir, runner=None):
    """Where the title's settings.xml of a run would be."""
    if runner == "kelvaroq":
        return os.path.join(run_dir, "kelvaroq", *XML_PARTS)
    return os.path.join(run_dir, *XML_PARTS)


def _flatten(element, prefix, out):
    for child in element:
        if child.tag in SKIPPED_FIELDS:
            continue
        name = prefix + child.tag
        if "value" in child.attrib:
            out[name] = child.attrib["value"].strip()
            continue
        parts = {grand.tag: grand.attrib.get("value") for grand in child}
        if set(parts) == {"width", "height"} and None not in parts.values():
            out[name] = "%sx%s" % (parts["width"].strip(), parts["height"].strip())
        elif set(parts) == {"numerator", "denominator"} and None not in parts.values():
            out[name] = "%s/%s" % (parts["numerator"].strip(), parts["denominator"].strip())
        elif len(child):
            _flatten(child, name + "/", out)
        elif child.text is not None and child.text.strip():
            out[name] = child.text.strip()


def parse_settings_xml(data):
    """The fields of a settings.xml (bytes or text) as {"graphics/gamma": "23", ...}."""
    try:
        root = ElementTree.fromstring(data)
    except ElementTree.ParseError as error:
        raise GameSettingsError("not well-formed XML: %s" % error) from None
    out = {}
    _flatten(root, "", out)
    if not out:
        raise GameSettingsError("no setting in it (root element <%s>)" % root.tag)
    return out


def read_settings_xml(path):
    """The fields of the settings.xml at `path`; raises OSError or GameSettingsError."""
    with open(path, "rb") as handle:
        return parse_settings_xml(handle.read())


def _items(text):
    return [item.strip() for item in text.split(", ") if item.strip()]


def logged_values(log):
    """What a source runner's log says about the title's own settings.

    `log` is a logcheck.Log, or the text or bytes of a log. Returns
    {"own": {key: value}, "put_in": {key: value}, "own_complete": bool, "lines": [the lines read]}:
    `own` holds the title's values before the runner's, `put_in` the runner's own values put
    over them at the first apply, `own_complete` is true when the log lists every option
    (yotikz) and false when it names only the options the runner put in (vodka, Kovak).
    """
    if not isinstance(log, logcheck.Log):
        log = logcheck.parse_log(log)
    own, put_in, lines = {}, {}, []
    complete = applied = False
    texts = [line.text for line in log.lines]
    index = 0
    while index < len(texts):
        text = texts[index]
        head = RX_OWN_HEAD.match(text)
        if head and not complete:
            complete = True
            lines.append(text)
            parts = _items(head.group(1))
            while index + 1 < len(texts) and RX_CONTINUATION.match(texts[index + 1]) \
                    and "=" in texts[index + 1]:
                index += 1
                lines.append(texts[index])
                parts.extend(_items(texts[index]))
            for item in parts:
                if "=" in item:
                    key, value = item.split("=", 1)
                    own[key.strip()] = value.strip()
            index += 1
            continue
        apply = RX_FIRST_APPLY.match(text)
        if apply and not applied:
            applied = True
            lines.append(text)
            if apply.group(1).startswith("ours put in: "):
                for item in _items(apply.group(1)[len("ours put in: "):]):
                    found = RX_PUT_IN.match(item)
                    if not found:
                        continue
                    put_in[found.group(1)] = found.group(2)
                    if found.group(3) is not None:
                        own.setdefault(found.group(1), found.group(3))
        held = RX_HELD_CAP.match(text)
        if held:
            lines.append(text)
            own.setdefault("frame_rate", held.group(1))
            put_in.setdefault("frame_rate", held.group(2))
        index += 1
    return {"own": own, "put_in": put_in, "own_complete": complete, "lines": lines}


def effective(logged):
    """The values in force after the first apply, as far as the log tells: own, with put_in over it."""
    values = dict(logged.get("own") or {})
    values.update(logged.get("put_in") or {})
    return values


def run_record(run_dir, runner=None, log=None):
    """The title's settings as a run's files show them.

    {"runner", "xml_file" (relative to the run folder) or None, "xml" {field: value} or None,
     "xml_problem" text or None, "xml_sha256", "xml_is_dump" (true: the title wrote the file during the
     run, so it holds the values then in force; false: Kelvaroq's launcher put it there before the start),
     "logged" (logged_values) or None, "log_file", "log_problem" text or None,
     "kelvaroq_own" {"console", "values"} or None (Kelvaroq's capabilities.json title_own)}.
    `log` may be given when the caller has read runner.log already.
    """
    run_dir = os.path.abspath(run_dir)
    run = _load_json(os.path.join(run_dir, "run.json"))
    run = run if isinstance(run, dict) else {}
    if runner is None:
        runner = run.get("runner", {}).get("name") if isinstance(run.get("runner"), dict) else None
    given = "settings_xml_given" in (run.get("flags") or [])
    record = {"runner": runner, "xml_file": None, "xml": None, "xml_problem": None, "xml_sha256": None,
              "xml_is_dump": runner != "kelvaroq" and not given, "xml_given": given, "logged": None,
              "log_file": None, "log_problem": None, "kelvaroq_own": None}
    path = xml_path(run_dir, runner)
    relative = os.path.relpath(path, run_dir)
    if os.path.isfile(path):
        record["xml_file"] = relative
        try:
            with open(path, "rb") as handle:
                data = handle.read()
            record["xml_sha256"] = hashlib.sha256(data).hexdigest()
            record["xml"] = parse_settings_xml(data)
        except (OSError, GameSettingsError) as error:
            record["xml_problem"] = "%s: %s" % (relative, error)
    elif runner == "kelvaroq":
        record["xml_problem"] = "%s does not exist (Kelvaroq's run folder held no settings.xml)" % relative
    else:
        record["xml_problem"] = "%s does not exist (the title saved no settings file in this run)" % relative
    if runner == "kelvaroq":
        own = _load_json(os.path.join(run_dir, "kelvaroq", "capabilities.json"))
        own = own.get("title_own") if isinstance(own, dict) else None
        if isinstance(own, dict) and isinstance(own.get("values"), dict):
            record["kelvaroq_own"] = {"console": own.get("console"),
                                      "values": {str(key): str(value) for key, value in own["values"].items()}}
        # Kelvaroq's engine prints the runners' settings lines to its stdout, which the launcher keeps as
        # %APPDATA%\Kelvaroq\session.log (session-previous.log after the next start); the adapter imports
        # both. In a job of several games they are the last two games': the one to read is the one whose
        # lines name the folder of the imported game.
        chosen, present, folder = _imported_session_log(run_dir, run)
        if chosen is None and present:
            record["log_problem"] = ("neither %s names the folder of the imported game (%s): their settings lines "
                                     "are another game's of Kelvaroq's job" % (
                                         " nor ".join("kelvaroq\\" + name for name in present), folder))
            return record
        if chosen is None:
            record["log_problem"] = ("Kelvaroq's engine prints the title's settings only into its session.log, "
                                     "and the run folder holds no copy of it (kelvaroq\\session.log)")
            return record
        log = logcheck.read_log(os.path.join(run_dir, "kelvaroq", chosen))
        record["log_file"] = "kelvaroq\\" + chosen
    else:
        record["log_file"] = "runner.log"
    if log is None:
        log = logcheck.read_log(os.path.join(run_dir, "runner.log"))
    if log.problem:
        record["log_problem"] = log.problem
        return record
    logged = logged_values(log)
    record["logged"] = logged
    if not logged["lines"]:
        record["log_problem"] = "%s has no line with the title's own settings (the title did not get that far)" % (
            record["log_file"] or "the log")
    return record


def _load_json(path):
    try:
        with open(path, "r", encoding="utf-8-sig") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return None


def _read_text(path):
    try:
        with open(path, "rb") as handle:
            return RX_ANSI.sub("", handle.read().decode("utf-8", "replace"))
    except OSError:
        return None


def _imported_session_log(run_dir, run):
    """(name of the imported session log that belongs to the imported game or None, names present, folder).

    The imported game's folder comes from run.json runner.kelvaroq (run_folder, and job_folder for a job of
    several games). Without it the first log present is taken, as before.
    """
    info = ((run.get("runner") or {}).get("kelvaroq") or {}) if isinstance(run.get("runner"), dict) else {}
    info = info if isinstance(info, dict) else {}
    run_folder, job_folder = info.get("run_folder"), info.get("job_folder")
    needle = None
    if isinstance(run_folder, str) and run_folder:
        needle = ("\\%s\\%s\\" % (job_folder, run_folder)) if isinstance(job_folder, str) and job_folder \
            else "\\%s\\" % run_folder
    present = [name for name in SESSION_LOGS if os.path.isfile(os.path.join(run_dir, "kelvaroq", name))]
    if needle is None:
        return (present[0] if present else None), present, None
    for name in present:
        text = _read_text(os.path.join(run_dir, "kelvaroq", name)) or ""
        if needle.lower() in text.replace("/", "\\").lower():
            return name, present, needle.strip("\\")
    return None, present, needle.strip("\\")


def temporal_aa(run_dir, record):
    """The title's temporal anti-aliasing field (taa) in force in a run:
    {"value", "requested", "source", "problem"}; value None when the files do not tell.

    Kelvaroq's engine logs `settings: title temporal AA requested=2.0 effective=1.0` (its session log and
    engine.log). A source runner leaves the title's own value unless settings.ini sets `taa`.
    """
    run_dir = os.path.abspath(run_dir)
    if record.get("runner") == "kelvaroq":
        candidates = []
        if record.get("log_file"):
            candidates.append(record["log_file"])
        candidates.append("kelvaroq\\engine.log")
        for relative in candidates:
            text = _read_text(os.path.join(run_dir, *relative.split("\\")))
            found = RX_TEMPORAL_AA.findall(text or "")
            if found:
                requested, value = found[-1]
                return {"value": normal_value(value), "requested": normal_value(requested), "source": relative,
                        "problem": None}
        return {"value": None, "requested": None, "source": None,
                "problem": "no line 'settings: title temporal AA requested= effective=' in %s"
                           % " or ".join(candidates)}
    ini = os.path.join(run_dir, "data", TITLE_FOLDER, "settings.ini")
    text = _read_text(ini)
    if text is None:
        return {"value": None, "requested": None, "source": None,
                "problem": "the run's data\\%s\\settings.ini cannot be read" % TITLE_FOLDER}
    for line in text.splitlines():
        match = re.match(r"^\s*taa\s*=\s*(\S+)\s*$", line)
        if match and match.group(1).lower() != "default":
            return {"value": normal_value(match.group(1)), "requested": None,
                    "source": "data\\%s\\settings.ini sets taa" % TITLE_FOLDER, "problem": None}
    own = ((record.get("logged") or {}).get("own") or {}).get("taa")
    if own is not None:
        return {"value": normal_value(own), "requested": None, "problem": None,
                "source": "settings.ini does not set taa; the title's own value in %s" % record.get("log_file")}
    return {"value": normal_value(SERIES_X["taa"]), "requested": None, "problem": None,
            "source": "settings.ini does not set taa, so the runner leaves the title's own value, %s on Series X "
                      "(title.console_preset checks the start values)" % SERIES_X["taa"]}


def check_temporal_aa(found, pins):
    """title.temporal_aa: (status, expected, observed, evidence). The value in force against the preset's pin,
    or against the title's own Series X value when the preset pins none."""
    want = normal_value((pins or {}).get("taa", SERIES_X["taa"]))
    expected = "%s (%s)" % (want, "pinned by the preset" if "taa" in (pins or {}) else "the title's own value")
    if found.get("value") is None:
        return "unknown", expected, "", found.get("problem") or "the run's files do not show it"
    observed = found["value"]
    if found.get("requested") is not None:
        observed += " (the title asked %s)" % found["requested"]
    if found["value"] == want:
        return "pass", expected, observed, found.get("source") or ""
    return "warn", expected, observed, (
        "%s: the title's temporal anti-aliasing field differs from the other runners'; what %s changes against "
        "%s is not known (an A/B run settles it: docs\\first-runs.md)" % (found.get("source"), found["value"], want))


def normal_key(name):
    """A field or option name reduced for loose matching: "advancedGraphics/grassLod" and "grass_lod" give "grasslod"."""
    return str(name).rsplit("/", 1)[-1].replace("_", "").replace("-", "").lower()


def normal_value(value):
    """A value reduced for comparison: on/true and off/false, numbers by their value, text by its letters."""
    if value is None:
        return None
    if isinstance(value, bool):
        return "on" if value else "off"
    text = str(value).strip()
    lower = text.lower()
    if lower in ("true", "on", "yes"):
        return "on"
    if lower in ("false", "off", "no"):
        return "off"
    try:
        number = float(text)
    except ValueError:
        return lower
    return "%.6g" % number


def same_value(a, b):
    return normal_value(a) == normal_value(b)


def find_value(record, field):
    """(value, where) of one field in a run record; (None, why not) when the files do not tell.

    A field with a "/" is a settings.xml path; one without is a runner's option key, read from
    the log's values in force and, failing that, from settings.xml by normal_key when exactly
    one field there matches.
    """
    xml = record.get("xml") if record.get("xml_is_dump", True) else None
    logged = record.get("logged")
    if "/" in field:
        if xml is None and record.get("xml") is not None:
            return None, ("%s was put into the data folder before the start (by Kelvaroq's launcher): it shows "
                          "what the title could load, not what was in force" % (record.get("xml_file") or "settings.xml"))
        if xml is None:
            return None, record.get("xml_problem") or "no settings.xml"
        if field in xml:
            return xml[field], "%s %s" % (record.get("xml_file") or "settings.xml", field)
        return None, "%s has no field %s" % (record.get("xml_file") or "settings.xml", field)
    if logged:
        values = effective(logged)
        if field in values:
            kind = "put in by the runner" if field in (logged.get("put_in") or {}) else "the title's own"
            return values[field], "%s, first settings apply (%s)" % (record.get("log_file") or "runner.log", kind)
    if xml:
        matches = [name for name in xml if normal_key(name) == normal_key(field)]
        if len(matches) == 1:
            return xml[matches[0]], "%s %s" % (record.get("xml_file") or "settings.xml", matches[0])
    why = []
    if logged is not None and not (logged.get("own_complete")):
        why.append("the runner logs the title's values only of the options it puts in")
    if record.get("log_problem"):
        why.append(record["log_problem"])
    if xml is None:
        if record.get("xml") is not None:
            why.append("%s shows what the title could load, not what was in force" % record.get("xml_file"))
        else:
            why.append(record.get("xml_problem") or "no settings.xml")
    else:
        why.append("settings.xml has no field named like %s" % field)
    return None, "; ".join(why)


def check_expected(record, expected):
    """Compare a run record with {field: value} the preset expects. Returns (status, observed, evidence)."""
    if not expected:
        return "unknown", "", "the preset names no title setting"
    wrong, missing, right = [], [], []
    for field, want in expected.items():
        value, where = find_value(record, field)
        if value is None:
            missing.append("%s (%s)" % (field, where))
        elif same_value(value, want):
            right.append("%s=%s" % (field, value))
        else:
            wrong.append("%s=%s, not %s (%s)" % (field, value, want, where))
    if wrong:
        return "fail", "; ".join(wrong), "; ".join(wrong + ["unproven: " + item for item in missing])
    if missing:
        return "unknown", ", ".join(right), "unproven: " + "; ".join(missing)
    return "pass", ", ".join(right), "%d of %d named settings as expected" % (len(right), len(expected))


def summary(record, pins=None):
    """The parts of a run record that go into checks.json (without the log lines).

    With `pins` ({key: value} the preset names) it also holds what report.compare shows: the value in
    force of each pin as far as the files prove it ("in_force"), and what the settings.xml the title
    could load holds against the Series X values ("file")."""
    logged = record.get("logged") or {}
    start = start_values(record)
    out = {
        "xml_file": record.get("xml_file"),
        "xml": record.get("xml"),
        "xml_problem": record.get("xml_problem"),
        "xml_sha256": record.get("xml_sha256"),
        "xml_is_dump": record.get("xml_is_dump"),
        "log_file": record.get("log_file"),
        "logged_own": logged.get("own") if logged else None,
        "logged_put_in": logged.get("put_in") if logged else None,
        "logged_own_complete": bool(logged.get("own_complete")) if logged else False,
        "log_problem": record.get("log_problem"),
        "start": {"console": start["console"], "values": len(start["values"]),
                  "off_series_x": {key: value for key, (value, _want) in
                                   _differences_from(start["values"], SERIES_X).items()}},
    }
    if pins:
        out["in_force"] = {}
        for key in pins:
            value, _where = find_value(record, key)
            out["in_force"][key] = value
        found = file_findings(record, pins)
        if found is not None:
            out["file"] = {"console": found["console"],
                           "unpinned_off": {key: value for key, (value, _want) in found["unpinned"].items()},
                           "pinned_off": {key: value for key, (value, _want) in found["pinned"].items()},
                           "unkeyed_off": {key: value for key, (value, _want) in found["unkeyed"].items()}}
    return out


def differences(records):
    """The title's settings that differ between runs.

    `records` is {label: run record (run_record or summary)}. Returns rows
    {"source": "settings.xml" or "log", "field": ..., "values": {label: value or None}}, one for
    every field that at least two runs show with different normalised values; a run that
    does not show the field has None. A field only one run shows is no difference: vodka and
    Kovak log the title's values only of the options they put in. settings.xml fields are
    compared with settings.xml fields and log keys with log keys; the two are not mixed
    (their names and spellings differ).
    """
    rows = []
    labels = list(records)

    def xml_of(record):
        return record.get("xml")

    def log_of(record):
        if "logged_own" in record or "logged_put_in" in record:
            if record.get("logged_own") is None and record.get("logged_put_in") is None:
                return None
            values = dict(record.get("logged_own") or {})
            values.update(record.get("logged_put_in") or {})
            return values
        logged = record.get("logged")
        return effective(logged) if logged else None

    for source, getter in (("settings.xml", xml_of), ("log", log_of)):
        tables = {label: getter(records[label]) for label in labels}
        present = [label for label in labels if tables[label] is not None]
        if len(present) < 2:
            continue
        fields = []
        for label in present:
            for field in tables[label]:
                if field not in fields:
                    fields.append(field)
        for field in fields:
            values = {label: tables[label].get(field) for label in present}
            shown = set(normal_value(value) for value in values.values() if value is not None)
            if len(shown) > 1:
                rows.append({"source": source, "field": field, "values": values})
    return rows


def compare_runs(run_dirs):
    """differences() for run folders, labelled by their folder names, with the reason a run shows nothing."""
    records = {}
    missing = {}
    for run_dir in run_dirs:
        label = os.path.basename(os.path.abspath(run_dir))
        record = run_record(run_dir)
        records[label] = record
        if record.get("xml") is None and not (record.get("logged") or {}).get("lines"):
            missing[label] = "; ".join(item for item in (record.get("xml_problem"), record.get("log_problem")) if item)
    return {"runs": list(records), "rows": differences(records), "nothing_from": missing}


def markdown(result):
    """A Markdown table of compare_runs' result."""
    runs = result.get("runs") or []
    lines = []
    if not result.get("rows"):
        lines.append("No difference in the title's own settings that the runs' files show.")
    else:
        lines.append("| Source | Setting | " + " | ".join(runs) + " |")
        lines.append("| --- | --- |" + " --- |" * len(runs))
        for row in result["rows"]:
            cells = [("" if row["values"].get(label) is None else str(row["values"][label])) if label in row["values"]
                     else "n/a" for label in runs]
            lines.append("| %s | %s | %s |" % (row["source"], row["field"], " | ".join(cells)))
    for label, why in sorted((result.get("nothing_from") or {}).items()):
        lines.append("")
        lines.append("%s: no title settings in its files (%s)." % (label, why))
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- the checks of a run's title settings

def _differences_from(values, reference, skip=()):
    """{key: (value, reference value)} where values differ from the reference (keys the reference has)."""
    return {key: (value, reference[key]) for key, value in values.items()
            if key in reference and key not in skip and not same_value(value, reference[key])}


def start_values(record):
    """The title's own start values a run's files show: {"values", "sources", "console"}.

    Source runners: the log (yotikz lists all 90, vodka and Kovak the start value of each option
    they put in). Kelvaroq: capabilities.json title_own (90 values and the console; whether Kelvaroq
    measures it in each run or copies it from its console-values.json is not known) and its
    session.log when imported.
    """
    values, sources = {}, []
    console = None
    own = record.get("kelvaroq_own")
    if own:
        values.update(own.get("values") or {})
        console = own.get("console")
        sources.append("kelvaroq\\capabilities.json title_own (%d values, console %s)" % (
            len(own.get("values") or {}), console or "not recorded"))
    logged = record.get("logged") or {}
    if logged.get("own"):
        for key, value in logged["own"].items():
            values.setdefault(key, value)
        sources.append("%s: %s" % (record.get("log_file") or "the log",
                                   "the title's own values at its first apply" if logged.get("own_complete")
                                   else "the title's value of each option the runner put in"))
    return {"values": values, "sources": sources, "console": console}


def check_console_preset(record, console):
    """title.console_preset: the title's start values are those of the console the preset names.

    Returns (status, observed, evidence). Only Series X has a reference here.
    """
    if console != "series-x":
        return "unknown", "", "rbench holds the title's start values for Series X only, not %s" % console
    found = start_values(record)
    values = found["values"]
    if not values:
        why = [item for item in (record.get("log_problem"),) if item]
        if record.get("runner") == "kelvaroq":
            why.append("kelvaroq\\capabilities.json has no title_own")
        return "unknown", "", "; ".join(why) or "no file of the run shows the title's start values"
    wrong = _differences_from(values, SERIES_X)
    if found["console"] not in (None, "series-x"):
        wrong["console"] = (found["console"], "series-x")
    evidence = "; ".join(found["sources"])
    if wrong:
        series_s = [key for key, (value, _want) in wrong.items()
                    if key in SERIES_S_DIFFERENT and same_value(value, SERIES_S_DIFFERENT[key])]
        observed = ", ".join("%s=%s (Series X: %s)" % (key, value, want) for key, (value, want) in sorted(wrong.items()))
        if series_s and len(series_s) >= len(wrong) - (1 if "console" in wrong else 0):
            observed += "; these are the title's Series S start values: it was started as Series S"
        return "fail", observed, evidence
    shown = len([key for key in values if key in SERIES_X])
    observed = "%d of %d start values shown, each the Series X value" % (shown, len(SERIES_X))
    if shown < len(SERIES_X):
        observed += " (this runner logs only the start value of each option it puts in)"
    return "pass", observed, evidence


def _xml_by_key(xml):
    """{option key: value} of the settings.xml fields a runner option sets."""
    return {key: xml[path] for path, key in XML_KEYS.items() if path in xml}


def file_findings(record, pins):
    """What a run's settings.xml holds against the Series X start values and the pins.

    Returns None without a readable file, else {"console", "unpinned" {key: (value, Series X)},
    "picture" {key: (value, Series X)} (unpinned, picture only), "pinned" {key: (value, pin)},
    "unkeyed" {field: (value, Series X)}}. Options that follow the preset (resolution, frame_rate) and
    those that change no work are left out.
    """
    xml = record.get("xml")
    if not xml:
        return None
    pins = {str(key): str(value) for key, value in (pins or {}).items() if "/" not in str(key)}
    by_key = _xml_by_key(xml)
    skip = set(PRESET_KEYS) | set(IRRELEVANT_KEYS)
    unpinned, picture, pinned = {}, {}, {}
    for key, value in by_key.items():
        if key in skip:
            continue
        if key in pins:
            if not same_value(value, pins[key]):
                pinned[key] = (value, pins[key])
        elif not same_value(value, SERIES_X.get(key)):
            (picture if key in PICTURE_ONLY_KEYS else unpinned)[key] = (value, SERIES_X.get(key))
    unkeyed = {field: (xml[field], want) for field, want in XML_UNKEYED_SERIES_X.items()
               if field in xml and not same_value(xml[field], want)}
    return {"console": xml.get(CONSOLE_FIELD), "unpinned": unpinned, "picture": picture, "pinned": pinned,
            "unkeyed": unkeyed}


def _pairs(table, word):
    return ", ".join("%s=%s (%s %s)" % (key, value, word, want) for key, (value, want) in sorted(table.items()))


def check_settings_file(record, pins):
    """title.settings_file: (status, observed, evidence).

    Source runners start without a settings.xml (the data folder holds only the save, the container
    and settings.ini), so a file in the run folder was written by the title during the run: a setup
    screen or a change in its own menu. It is a dump of the settings then in force, so a pin or an
    unpinned field off its value there fails the run.
    Kelvaroq's launcher puts its profile's settings.xml into the run before the start. Any field of
    it that a runner option sets and that the preset does not pin would be in force if the title
    applies the file (experiment E1): that fails the run until the preset pins it.
    """
    kelvaroq = record.get("runner") == "kelvaroq"
    want = ("every field of the settings.xml the title could load that a runner option sets is pinned or at "
            "its Series X value" if kelvaroq else "no settings.xml written by the title during the run")
    if record.get("xml_given"):
        return "warn", "a settings.xml was put into the data folder before the start (an experiment)", (
            "%s (sha256 %s): bench.py run --settings-xml; what the title did with it is in runner.log (lines "
            "'the title's settings held a cap of')" % (record.get("xml_file"), (record.get("xml_sha256") or "?")[:12]))
    if record.get("xml") is None:
        problem = record.get("xml_problem") or ""
        if record.get("xml_file"):
            return "unknown", "", problem
        if kelvaroq:
            return "pass", "no settings.xml in Kelvaroq's run folder", \
                problem + "; the title had no file to load, like the source runners"
        return "pass", "no settings.xml", problem + "; the title had no file to load and saved none, so every " \
            "setting that is not pinned kept its Series X start value"
    found = file_findings(record, pins)
    where = "%s (sha256 %s, %s)" % (record.get("xml_file"), (record.get("xml_sha256") or "?")[:12],
                                   found["console"] or "no console named")
    if kelvaroq:
        if found["unpinned"]:
            return "fail", _pairs(found["unpinned"], "Series X"), (
                "%s: these fields have a runner option, are not pinned by the preset and would be in force if "
                "the title applies the file; pin them in the preset (settings and kelvaroq.set)" % where)
        observed = "every keyed field at its Series X value or pinned"
        if found["pinned"]:
            observed += "; the file's own values of the pinned fields: " + _pairs(found["pinned"], "pin")
        if found["picture"]:
            return "warn", observed + "; picture only: " + _pairs(found["picture"], "Series X"), (
                "%s: it changes the picture, not the work, if the title applies the file" % where)
        return "pass", observed, where
    if found["pinned"] or found["unpinned"]:
        return "fail", "; ".join(item for item in (_pairs(found["pinned"], "pin"),
                                                   _pairs(found["unpinned"], "Series X"),
                                                   _pairs(found["picture"], "Series X")) if item), (
            "%s: the title saved these values during the run (a setup screen or its menu)" % where)
    if found["picture"]:
        return "warn", "picture only: " + _pairs(found["picture"], "Series X"), (
            "%s: the title saved its settings during the run (a setup screen or its menu); the values that change "
            "the work equal the pins and the Series X values" % where)
    return "warn", "the title saved its settings during the run; their values equal the pins and the Series X " \
        "values", "%s: a setup screen or a change in the title's menu" % where


def check_file_applied(record, pins):
    """title.file_applied, Kelvaroq only: what would change if the title applied the settings.xml that
    Kelvaroq's launcher put into the run. Returns None when there is no such file."""
    if record.get("runner") != "kelvaroq" or record.get("xml") is None:
        return None
    found = file_findings(record, pins)
    other_console = bool(found["console"] and found["console"] != "Xbox Series X")
    if TITLE_APPLIES_SETTINGS_XML is False:
        return "pass", "the title does not apply a settings.xml after its first settings apply", (
            "the settings-file experiment (docs\\first-runs.md), entered in rbench\\gamesettings.py: %s changes "
            "nothing" % record.get("xml_file"))
    if other_console and TITLE_TAKES_OTHER_CONSOLE_XML is False:
        return "pass", "the title does not take a settings.xml written on %s" % found["console"], (
            "the settings-file experiment (docs\\first-runs.md), entered in rbench\\gamesettings.py: %s changes "
            "nothing" % record.get("xml_file"))
    residual = []
    if found["unkeyed"]:
        residual.append("fields no runner can set: " + _pairs(found["unkeyed"], "Series X"))
    if found["pinned"]:
        residual.append("pinned fields that hold only if Kelvaroq writes its --set values at every settings apply "
                        "as the source runners do (not seen in Kelvaroq): " + _pairs(found["pinned"], "pin"))
    if found["console"] and found["console"] != "Xbox Series X":
        residual.append("the file was written on %s" % found["console"])
    if not residual:
        return "pass", "the file's fields equal the Series X values and the pins", \
            "whether or not the title applies %s, it changes nothing" % record.get("xml_file")
    if TITLE_APPLIES_SETTINGS_XML is True and (not other_console or TITLE_TAKES_OTHER_CONSOLE_XML is True):
        return "unknown", "; ".join(residual), (
            "the title applies %s (the settings-file experiment): the residual above is in force unless Kelvaroq "
            "writes its --set values at every settings apply, which its logs do not show" % record.get("xml_file"))
    return "unknown", "; ".join(residual), (
        "Kelvaroq's launcher put %s into the run's data folder. Whether the title applies a settings.xml after "
        "its first settings apply, and whether it takes a file written on another console, is not known: the "
        "settings-file experiment of docs\\first-runs.md settles it with two short starts of vodka; the residual "
        "above is in force only if it does" % record.get("xml_file"))


PROFILE_WANT = "rbench's copy of the settings profile container in the data folder, unchanged by the run"


def container_now(run_dir, record):
    """The digest of the profile container in a source runner's data folder as it is now, or None."""
    from rbench import datadir
    relative = (record or {}).get("container")
    if not relative:
        return None
    folder = os.path.join(run_dir, "data", TITLE_FOLDER, *str(relative).split("/"))
    if not os.path.isdir(folder):
        return None
    return {"sha256": datadir.digest(datadir._container_files(folder)),
            "versions": sorted(name for name in os.listdir(folder) if os.path.isdir(os.path.join(folder, name)))}


def check_profile_container(run_dir, run):
    """title.profile_container: (status, observed, evidence) from run.json profile_container and, for a
    source runner, the container in the run's data folder after the run."""
    record = run.get("profile_container") if isinstance(run, dict) else None
    runner = ((run or {}).get("runner") or {}).get("name") if isinstance((run or {}).get("runner"), dict) else None
    if not isinstance(record, dict):
        return "unknown", "", "run.json does not record the settings profile container"
    if not record.get("in_place"):
        return "warn", "no settings profile container", (
            "%s: without it the title shows its first-run setup, and its profile options (camera, controls, "
            "display) are a fresh profile's, not the ones the other runs have" % (record.get("reason") or "not in place"))
    name = "%s %s, sha256 %s" % (record.get("name") or "container", "/".join(record.get("versions") or []),
                                 str(record.get("sha256") or "?")[:12])
    same = record.get("manifest_match") is True or record.get("same_as_vendor") is True
    if not same:
        if record.get("manifest_match") is None and record.get("same_as_vendor") is None:
            return "warn", name, ("rbench's vendor manifest does not list the container's hashes, so it cannot be "
                                  "told whether the other runs had the same profile options (run: bench.py setup)")
        return "warn", name, ("it is not rbench's vendor copy (vendor: %s): the player's profile options may differ "
                              "from the other runs'" % (str(record.get("vendor_sha256") or "not listed")[:12]))
    if runner == "kelvaroq":
        return "pass", name, "Kelvaroq's run folder holds the same container as rbench's vendor copy"
    now = container_now(run_dir, record)
    if now is None:
        return "unknown", name, "the container is no longer in the run's data folder"
    if now["sha256"] != record.get("sha256"):
        return "warn", "%s; now %s" % (name, "/".join(now["versions"])), (
            "the title saved the player's profile during the run (a setup screen or a change in its menu)")
    return "pass", name, "as rbench's vendor copy, unchanged after the run"
