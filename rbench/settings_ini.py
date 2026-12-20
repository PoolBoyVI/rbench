# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""settings.ini of the runners: what each profile accepts, and how to write one from a preset.

How the runners read the file (one mechanism, read in the sources of alder v0.7.4,
Birch v1.1.0 and spruce v2.7; paths are relative to each source tree):

- The file is <data dir>\7952987A\settings.ini. Lines are `key = value`; a line that
  starts with `;`, `#` or `[` is a comment or a section header, and a value ends at the
  first `;` or `#`. A key is found by its name whatever section it stands under.
  alder crates\larp-hle\src\settings\file.rs:22-30, Birch engine\services\src\settings\file.rs:22-30,
  spruce crates\spruce-hle\src\settings\file.rs:20-28.
- A key that is not in the file is at `default`: every option starts as `wanted: None`
  and only a line of the file changes that. alder crates\larp-hle\src\settings.rs:492-545,
  Birch engine\services\src\settings.rs:433-485, spruce crates\spruce-hle\src\settings.rs:282-333.
- An unknown key, a value the option does not take, a line that is not `key = value`, and
  the launch-only key `resolution` each give a `WARN ... settings: <path> line N: ...` line
  and are ignored (the same lines of the three files).
- The runner writes the file in two cases only: when there is none at the start (it then
  prints `settings       <path> written with its defaults`), and when a value is changed
  in its F10 menu. alder settings.rs:454-468 and settings\menu.rs:685, Birch settings.rs:407-421
  and settings\menu.rs:612, spruce settings.rs:256-270 and settings\menu.rs:203.
- spruce does not take a byte order mark off the first line (its file.rs:39-44 has no
  such step; alder and Birch file.rs:41-43 have one), so the file is written without one.

So the file written here holds the preset's keys and nothing else: one comment line, the
section headers and one line per key. Every other option stays at its default, and the
runner has no reason to touch the file.

The option tables below were read from the three sources (alder crates\larp-game\src\settings.rs,
Birch engine\title\src\settings.rs, spruce crates\spruce-game\src\settings.rs). Their sizes
are the totals the runners print in their `settings` line: 116, 112 and 96 options
without the launch-only one. tests\test_settings_ini.py compares them with the sources
again when RBENCH_REAL_DATA names a folder that holds them.

The tables belong to a runner's profile (runners.PROFILES), not to its id: a runner "my-alder" of
profile alder gets alder's table. A runner of the generic profile (larp-generic: a fork of the LARP
family) gets alder's table, and the preset's keys are checked against the strings of its exe
(known_keys): a key the exe does not know is left out of the file and reported, so that the run says
which conditions it could not set instead of the runner warning about lines it ignores.
"""
import os

RUNNERS = ("alder", "birch", "spruce")
GENERIC = "larp-generic"
PROFILE_TABLES = {"alder": "alder", "birch": "birch", "spruce": "spruce", GENERIC: "alder"}
TITLE_FOLDER = "7952987A"
LAUNCH_ONLY = ("resolution",)


class SettingsError(ValueError):
    """A preset asks a runner for a key or a value it does not have."""


def _span(first, last):
    return "|".join(str(number) for number in range(first, last + 1))


# One row per option, in the order of the runner's own table: key, the suffix of the
# environment variable that overrides it (None: no variable), the values it takes.
_PICTURE_ALDER = (
    ("resolution", "RESOLUTION", "3840x2400|3840x2160|3440x1440|2560x1600|2560x1440|1920x1200|1920x1080|1680x1050|1664x936|1280x800|1280x720"),
    ("display_mode", "DISPLAY_MODE", "borderless|windowed"),
    ("hdr", "HDR", "off|on"),
    ("frame_rate", "FRAME_RATE", "20|30|40|60"),
    ("upscaler", "UPSCALER", "off|dlss|fsr|xess"),
    ("upscaler_mode", "UPSCALER_SCALE", "native|ultra quality|quality|balanced|performance|ultra performance"),
    ("upscaler_sharpening", "SHARPENING", "off|0.1|0.2|0.3|0.4|0.5|0.6|0.7|0.8|0.9|1"),
    ("upscaler_sharpener", "SHARPENER", "rcas|cas"),
    ("ray_reconstruction", "RR", "off|on"),
    ("neural_rendering", None, "off|on"),
    ("neural_rendering_scale", None, "100%|75%|50%|25%"),
    ("frame_generation", "FRAME_GENERATION", "off|2x|3x|4x"),
    ("frame_generator", "FRAME_GENERATOR", "dlss|fsr|xess"),
    ("reflex", "REFLEX", "off|on|boost"),
    ("frame_warp", None, "off|on"),
    ("frame_warp_reach", "FRAME_WARP_MAX_DEG", "1.0|1.5|1.9|2.5|3.0|4.0"),
    ("texture_detail", "TEXTURE_DETAIL", "full|1 level down|2 levels down"),
    ("depth_of_field", "DEPTH_OF_FIELD", "off|on"),
    ("first_person", "FIRST_PERSON", "off|on"),
    ("first_person_fov", None, _span(70, 120)),
    ("vignette", "VIGNETTE", "off|on"),
    ("aim_vignette", "AIM_VIGNETTE", "off|on"),
    ("dark_edges", "DARK_EDGES", "off|on"),
    ("heat_haze", "HEAT_HAZE", "off|on"),
    ("draw_scale", "DRAW_SCALE", "20%|30%|40%|50%|60%|70%|80%|90%|100%|125%|150%"),
    ("crowd_density", "CROWD_DENSITY", "0%|10%|25%|40%|50%|65%|75%|85%|100%|125%|150%"),
    ("traffic_density", "TRAFFIC_DENSITY", "0%|10%|25%|40%|50%|65%|75%|85%|100%|125%|150%"),
    ("scaling_mode", None, "1/1|1/2|2/3|3/4|4/5|5/6|7/8|9/10|11/12|14/15|29/30"),
    ("taa", None, "0|1|2"),
    ("motion_blur", None, "off|on"),
    ("motion_blur_limit", None, "4|8|12|16|24|32"),
    ("motion_blur_scale", None, "0.25|0.5|0.75|1|1.5|2"),
    ("gamma", None, _span(0, 30)),
    ("sync_interval", None, "1|2|3|4"),
    ("rain_fix", None, "off|on"),
    ("panel_scale", "PANEL_SCALE", "75%|100%|125%|150%|200%"),
)
_PICTURE_SPRUCE = (
    ("resolution", "RESOLUTION", "3840x2160|2560x1440|1920x1080|1664x936|1280x720|5120x1440|3840x1600|3440x1440|2560x1080"),
    ("frame_rate", "FRAME_RATE", "30|40|60"),
    ("upscaler", "UPSCALER", "off|dlss|fsr"),
    ("upscaler_mode", "UPSCALER_SCALE", "quality|balanced|performance|ultra performance"),
    ("upscaler_sharpening", "SHARPENING", "off|0.1|0.2|0.3|0.4|0.5|0.6|0.7|0.8|0.9|1"),
    ("frame_generation", "FRAME_GENERATION", "off|2x|3x|4x"),
    ("frame_generator", "FRAME_GENERATOR", "dlss|fsr"),
    ("reflex", "REFLEX", "off|on|boost"),
    ("texture_detail", "TEXTURE_DETAIL", "full|1 level down|2 levels down"),
    ("scaling_mode", None, "1/1|1/2|2/3|3/4|4/5|5/6|7/8|9/10|11/12|14/15|29/30"),
    ("taa", None, "0|1|2"),
    ("motion_blur", None, "off|on"),
    ("motion_blur_limit", None, "4|8|12|16|24|32"),
    ("motion_blur_scale", None, "0.25|0.5|0.75|1|1.5|2"),
    ("gamma", None, _span(0, 30)),
    ("sync_interval", None, "1|2|3|4"),
)
_UNTESTED = (
    ("desired_fps", None, "30|40|60"),
    ("directional_shadow_quality", None, "low|medium|high|ultra"),
    ("global_illumination_quality", None, "low|medium|high|ultra"),
    ("graphics_quality_preset", None, "0|1|2|3"),
    ("lighting_quality", None, "low|medium|high|ultra"),
    ("local_shadow_quality", None, "low|medium|high|ultra"),
    ("mirror_quality", None, "low|medium|high|ultra"),
    ("particle_quality", None, "low|medium|high|ultra"),
    ("reflection_quality", None, "low|medium|high|ultra"),
    ("subsurface_scatter_quality", None, "low|medium|high|ultra"),
    ("tessellation", None, "low|medium|high|ultra"),
    ("texture_quality", None, "low|medium|high|ultra"),
    ("volumetrics_quality", None, "low|medium|high|ultra"),
    ("water_quality", None, "low|medium|high|ultra"),
    ("async_compute_enabled", None, "off|on"),
    ("alpha_transmission", None, "low|medium|high|ultra"),
    ("bvh_quality", None, "low|medium|high|ultra"),
    ("damage_models_enabled", None, "off|on"),
    ("decal_quality", None, "low|medium|high|ultra"),
    ("decoration_resolution_shift", None, "0|1|2|3"),
    ("deepsurface_quality", None, "low|medium|high|ultra"),
    ("directional_screen_space_shadow_quality", None, "0|1|2|3"),
    ("fur_display_quality", None, "low|medium|high|ultra"),
    ("grass_lod", None, "0.25|0.5|0.75|1|1.5|2|4"),
    ("hair_gpu_memory_budget", None, "low|medium|high|ultra"),
    ("hair_simulation_quality", None, "low|medium|high|ultra"),
    ("lod_scale", None, "0.25|0.5|0.75|1|1.5|2|4"),
    ("tex_lod_scale_global", None, "0.25|0.5|0.75|1|1.5|2|4"),
    ("tex_lod_scale_mat_high", None, "0.0625|0.125|0.1875|0.25|0.375|0.5|1"),
    ("tex_lod_scale_mat_med", None, "0.125|0.25|0.375|0.5|0.75|1|2"),
    ("tex_lod_scale_mat_low", None, "0.25|0.5|0.75|1|1.5|2|4"),
    ("tex_lod_scale_buildings", None, "0.25|0.5|0.75|1|1.5|2|4"),
    ("tex_lod_scale_objects", None, "0.25|0.5|0.75|1|1.5|2|4"),
    ("tex_lod_scale_hd", None, "0.25|0.5|0.75|1|1.5|2|4"),
    ("tex_lod_scale_orphan_hd", None, "0.25|0.5|0.75|1|1.5|2|4"),
    ("tex_lod_scale_lod", None, "0.5|1|1.5|2|3|4|8"),
    ("tex_lod_scale_slod1", None, "1|2|3|4|6|8|16"),
    ("tex_lod_scale_slod2", None, "2|4|6|8|12|16|32"),
    ("tex_lod_scale_slod3", None, "4|8|12|16|24|32|64"),
    ("tex_lod_scale_slod4", None, "8|16|24|32|48|64|128"),
    ("small_cull_threshold", None, "0|0.5|1|2|4"),
    ("max_tex_upgrades_per_frame", None, "1|2|5|10|20|40"),
    ("texture_streaming_quality", None, "low|medium|high|ultra"),
    ("lens_flares_screen_res_div_exponent", None, "0|1|2|3|4"),
    ("ped_max_texture_quality", None, "low|medium|high|ultra"),
    ("ped_prop_max_texture_quality", None, "low|medium|high|ultra"),
    ("pom_quality", None, "low|medium|high|ultra"),
    ("rt_directional_shadows", None, "low|medium|high|ultra"),
    ("rt_local_shadows", None, "low|medium|high|ultra"),
    ("rt_lod_light_shadows", None, "off|on"),
    ("rt_dynamic_shadows", None, "off|on"),
    ("shadow_alpha_shadow_quality", None, "low|medium|high|ultra"),
    ("shadow_alpha_tinted_shadows", None, "off|on"),
    ("shadow_grass_shadows", None, "low|medium|high|ultra"),
    ("shadow_long_shadows", None, "off|on"),
    ("shadow_particle_shadows", None, "off|on"),
    ("shadow_soft_shadows", None, "low|medium|high|ultra"),
    ("sharpen_intensity", None, "0|0.25|0.5|0.75|1|1.25|1.5|2"),
    ("ssro_sample_count", None, "1|2|4|8"),
    ("transfer_queues_enabled", None, "off|on"),
    ("tree_quality", None, "low|medium|high|ultra"),
    ("tree_tessellation_enabled", None, "off|on"),
    ("imposter_quality", None, "low|medium|high|ultra"),
    ("vehicle_lod_bias", None, "-1|-0.5|0|0.5|1"),
    ("vehicle_max_texture_quality", None, "low|medium|high|ultra"),
    ("vehicle_hd_count", None, "0|1|2|3|4|6|8"),
    ("volumetrics_lighting_quality", None, "low|medium|high|ultra"),
    ("volumetrics_raymarch_resolution_unclamped", None, "off|on"),
    ("water_lighting_quality", None, "low|medium|high|ultra"),
    ("water_reflection_res_x", None, "256|512|1024|2048"),
    ("water_reflection_res_y", None, "128|256|512|1024"),
    ("water_reflection_ssr", None, "off|on"),
    ("water_simulation_quality", None, "low|medium|high|ultra"),
    ("water_surface_wave_sim_quality", None, "low|medium|high|ultra"),
    ("water_tessellation_quality", None, "low|medium|high|ultra"),
    ("weapon_max_texture_quality", None, "low|medium|high|ultra"),
    ("world_height_shadow_quality", None, "0|1|2|3"),
    ("map_msaa", None, "off|on"),
    ("vrs_enabled", None, "off|on"),
    ("timecycle_quality", None, "low|medium|high|ultra"),
    ("manual_mip_bias", None, "-2|-1|-0.5|0|0.5|1"),
)

_BIRCH_LACKS = ("neural_rendering", "neural_rendering_scale", "frame_warp_reach", "rain_fix")
_PICTURE = {
    "alder": _PICTURE_ALDER,
    "birch": tuple(row for row in _PICTURE_ALDER if row[0] not in _BIRCH_LACKS),
    "spruce": _PICTURE_SPRUCE,
}


class Option:
    __slots__ = ("key", "section", "env", "values")

    def __init__(self, key, section, env, values):
        self.key = key
        self.section = section
        self.env = env
        self.values = values

    def canonical(self, value):
        """The value in the spelling of the runner's table, or None if the option does not take it."""
        wanted = str(value).strip().lower()
        for text in self.values:
            if text.lower() == wanted:
                return text
        return None


def profile_name(runner):
    """The profile of a runner: a RunnerDef's profile, or the name itself (alder, birch, spruce, larp-generic)."""
    profile = getattr(runner, "profile", None)
    if profile is not None:
        return getattr(profile, "name", profile)
    return runner


def table_name(runner):
    """The option table a runner uses (larp-generic: alder's)."""
    name = profile_name(runner)
    if name not in PROFILE_TABLES:
        raise SettingsError("no settings.ini for runner %r: only the profiles %s have one"
                            % (name, ", ".join(PROFILE_TABLES)))
    return PROFILE_TABLES[name]


def preset_block(preset, runner):
    """The preset's `runners.<profile>` block for a runner: larp-generic takes its own block when the preset has
    one, else alder's (the family it forks)."""
    blocks = preset.get("runners") or {}
    name = profile_name(runner)
    if name == GENERIC and GENERIC not in blocks:
        name = "alder"
    return blocks.get(name) or {}


def _need_runner(runner):
    table_name(runner)


def options(runner):
    """Every option of the runner's table by key, in the order of its own table."""
    table = {}
    for section, rows in (("picture", _PICTURE[table_name(runner)]), ("untested", _UNTESTED)):
        for key, env, values in rows:
            table[key] = Option(key, section, env, tuple(values.split("|")))
    return table


def option_count(runner):
    """The total the runner prints in its `settings` line: every option but the launch-only one."""
    return len([key for key in options(runner) if key not in LAUNCH_ONLY])


def known_keys_of_exe(path, keys):
    """The keys whose names occur in the exe's bytes (ASCII or UTF-16), or None when the file cannot be read.
    A generic runner's table is alder's; this is how rbench learns which of its keys the fork still has."""
    try:
        with open(path, "rb") as handle:
            data = handle.read()
    except OSError:
        return None
    found = set()
    for key in keys:
        if key.encode("ascii") in data or key.encode("utf-16-le") in data:
            found.add(key)
    return found


def _text(value):
    if isinstance(value, bool):
        return "on" if value else "off"
    if isinstance(value, float) and value == int(value):
        return str(int(value))
    return str(value).strip()


def _wanted(preset, runner):
    own = preset_block(preset, runner)
    wanted = {}
    for key, value in (preset.get("settings") or {}).items():
        wanted[key] = value
    for key in own.get("settings_remove") or []:
        wanted.pop(key, None)
    for key, value in (own.get("settings") or {}).items():
        wanted[key] = value
    return wanted


def dropped_settings(preset, runner, known_keys):
    """The keys of the preset that a generic runner's exe does not know (empty without known_keys)."""
    if known_keys is None or profile_name(runner) != GENERIC:
        return []
    return sorted(key for key, value in _wanted(preset, runner).items()
                  if _text(value).lower() != "default" and key not in LAUNCH_ONLY and key not in known_keys)


def runner_settings(preset, runner, known_keys=None):
    """The keys the preset sets in this runner's file, with the values in the runner's spelling.

    The preset's `settings`, without the runner's `settings_remove`, with the runner's own
    `settings` laid over them. A value of `default` means the key is left out. The order is
    the runner's table order, which is also the order of its `settings` log line. For a generic
    runner, keys outside known_keys (the strings of its exe) are left out (dropped_settings).
    """
    table = options(runner)
    shown = profile_name(runner)
    dropped = set(dropped_settings(preset, runner, known_keys))
    result = {}
    problems = []
    for key, value in _wanted(preset, runner).items():
        text = _text(value)
        if text.lower() == "default" or key in dropped:
            continue
        option = table.get(key)
        if option is None:
            problems.append("%s has no option %r" % (shown, key))
        elif key in LAUNCH_ONLY:
            problems.append("%r is given at the launch through the environment (%s), not in settings.ini"
                            % (key, option.env))
        elif option.canonical(text) is None:
            problems.append("%s option %r does not take %r (it takes: default, %s)"
                            % (shown, key, text, ", ".join(option.values)))
        else:
            result[key] = option.canonical(text)
    if problems:
        raise SettingsError("; ".join(problems))
    return {key: result[key] for key in table if key in result}


def printed_value(runner, key, value):
    r"""The value as the runner's `settings` log line prints it.

    alder and Birch print the upscaler's `off` under its menu label (alder
    crates\larp-hle\src\settings.rs:91-93, Birch engine\services\src\settings.rs:90-92) and the
    first-person angle with its unit; spruce prints every value as the file has it.
    """
    if table_name(runner) in ("alder", "birch"):
        if key == "upscaler" and value == "off":
            return "Game Default (TAAU)"
        if key == "first_person_fov":
            return "%s deg" % value
    return value


def render(preset, runner, known_keys=None):
    """The text of settings.ini for this preset and runner."""
    table = options(runner)
    settings = runner_settings(preset, runner, known_keys)
    title = str(preset.get("title") or "").encode("ascii", "replace").decode("ascii")
    shown = str(getattr(runner, "name", runner)).encode("ascii", "replace").decode("ascii")
    lines = ["; rbench preset %s for %s: %s" % (preset.get("name", "?"), shown, title.replace("\n", " "))]
    for section in ("picture", "untested"):
        keys = [key for key in settings if table[key].section == section]
        if not keys:
            continue
        lines.append("")
        lines.append("[%s]" % section)
        for key in keys:
            lines.append("%s = %s" % (key, settings[key]))
    return "\n".join(lines) + "\n"


def write_settings(preset, runner, path, known_keys=None):
    """Write the runner's settings.ini for the preset to `path` (the file itself, not its folder).
    Returns {"keys": the keys written, "dropped": the keys a generic runner's exe does not know}."""
    text = render(preset, runner, known_keys)
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    with open(path, "w", encoding="ascii", newline="\n") as handle:
        handle.write(text)
    return {"keys": list(runner_settings(preset, runner, known_keys)),
            "dropped": dropped_settings(preset, runner, known_keys)}


def parse(text):
    """Read settings.ini text by the runners' own rule. Returns (values by key, stray line numbers)."""
    values = {}
    strays = []
    for number, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if not stripped or stripped[0] in ";#":
            continue
        if stripped[0] == "[":
            if not stripped.endswith("]"):
                strays.append(number)
            continue
        if "=" not in stripped:
            strays.append(number)
            continue
        key, value = stripped.split("=", 1)
        for mark in ";#":
            value = value.split(mark, 1)[0]
        values[key.strip()] = value.strip()
    return values, strays


def read_settings(path):
    """The `key = value` lines of a settings.ini file as a dict."""
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        return parse(handle.read())[0]
