# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""Configuration: the settings file, and the configuration dict (cfg) every engine function takes.

The settings file is <data root>\settings.json (paths.data_root(): %LOCALAPPDATA%\rbench, or RBENCH_DATA_ROOT),
schema rbench-settings-1 (design 7.3.2):

    {"schema": "rbench-settings-1", "setup_done": false, "game_exe": "<absolute path, local only>",
     "library_dir": null, "runs_dir": null, "capture": {"backend": "auto"},
     "updates": {"check": true, "last_check_utc": null},
     "kelvaroq": {"mode": "auto", "install_dir": null, "data_dir": null},
     "save": {"active": null}, "profile": {"active": null},
     "defaults": {"preset": null, "zones": "all", "repeats": 3, "warm": true, "order": "interleaved",
                  "provider": "shvi", "input": "keys", "kelvaroq_parity": true},
     "advanced": {"runner_rights": "standard"}}

defaults.preset null means "by graphics vendor" (presets.default_preset_name); kelvaroq paths null mean Kelvaroq's
default folders. cfg = these keys plus work_dir (the data root) and fake, plus the keys the other modules still read
from the configuration of the command-line tool this grew out of (presentmon_exe, presentmon_sha256,
profile_container, kelvaroq.game and kelvaroq.timeout_s, runners, vise).

`bench.py --config <file>` (or RBENCH_CONFIG) still names a file, for tests and fake mode. It may be a settings file
(settings.example.json) or a configuration file of the old form:

    {"work_dir": "D:\data\rbench", "game_exe": "D:\Games\Title\game_scarlett_master.exe", "fake": false,
     "presentmon_exe": "...", "presentmon_sha256": "...", "profile_container": "...",
     "kelvaroq": {"install_dir": "...", "data_dir": "...", "game": "1", "timeout_s": null},
     "runners": {"vodka": {"exe": "D:\build\vodka\vodka.exe", "cache_dir": "D:\cache\vodka",
                           "shader_replace": "...", "source_dir": "..."}}}

Either is laid over the defaults. String values may hold %NAME% environment references, which are expanded on load.
"""
import copy
import json
import os
import re

from . import fileio, paths

SETTINGS_SCHEMA = "rbench-settings-1"
CONFIG_ENV = "RBENCH_CONFIG"
RUNNER_NAMES = ("vodka", "kovak", "yotikz")
PRESENTMON_NAME = "PresentMon-2.6.1-x64.exe"
PRESENTMON_SHA256 = "809C339627136CB618B1C702A330045614D90BED42A9A4C74F0D817D8142845A"

CAPTURE_BACKENDS = ("auto", "direct", "broker", "fake")
KELVAROQ_MODES = ("auto", "off")
ORDERS = ("interleaved", "grouped")
RUNNER_RIGHTS = ("standard", "inherit")
PROVIDERS = ("shvi", "vise")
INPUTS = ("keys", "script")
MAX_REPEATS = 20

_ENV_REFERENCE = re.compile(r"%([A-Za-z_][A-Za-z0-9_()]*)%")
_PRESET_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
_ZONES = re.compile(r"^(all|\d+(,\d+)*)$")
_RUNNER_KEYS = {"exe": True, "cache_dir": True, "shader_replace": False, "source_dir": False}
_KELVAROQ_KEYS = ("mode", "install_dir", "data_dir", "game", "timeout_s")
# Keys the Kelvaroq adapter reads that only its tests set: "cli" replaces the program that is started and
# "engine_exe" the engine's process name. A configuration file that names them is refused.
_KELVAROQ_TEST_KEYS = ("cli", "engine_exe")
_KELVAROQ_DEFAULTS = {"install_dir": "%LOCALAPPDATA%\\Programs\\Kelvaroq", "data_dir": "%APPDATA%\\Kelvaroq"}
SETTINGS_KEYS = ("schema", "setup_done", "game_exe", "library_dir", "runs_dir", "capture", "updates", "kelvaroq",
                 "save", "profile", "defaults", "advanced")
_SETTINGS_BLOCKS = ("capture", "updates", "kelvaroq", "save", "profile", "defaults", "advanced")
# Keys of the old configuration form that the engine's other modules still read.
LEGACY_KEYS = ("work_dir", "presentmon_exe", "presentmon_sha256", "fake", "runners", "profile_container", "vise")
_TOP_KEYS = tuple(dict.fromkeys(SETTINGS_KEYS + LEGACY_KEYS))


class ConfigError(Exception):
    pass


# ---------------------------------------------------------------- the settings

def default_settings():
    """The settings of a fresh install (7.3.2)."""
    return {
        "schema": SETTINGS_SCHEMA,
        "setup_done": False,
        "game_exe": "",
        "library_dir": None,
        "runs_dir": None,
        "capture": {"backend": "auto"},
        "updates": {"check": True, "last_check_utc": None},
        "kelvaroq": {"mode": "auto", "install_dir": None, "data_dir": None},
        "save": {"active": None},
        "profile": {"active": None},
        "defaults": {"preset": None, "zones": "all", "repeats": 3, "warm": True, "order": "interleaved",
                     "provider": "shvi", "input": "keys", "kelvaroq_parity": True},
        "advanced": {"runner_rights": "standard"},
    }


def _choice(problems, where, value, allowed):
    if value not in allowed:
        problems.append("%s must be one of %s, not %r" % (where, ", ".join(allowed), value))


def _optional_path(problems, where, value):
    if value is None or value == "":
        return
    if not isinstance(value, str) or not os.path.isabs(value):
        problems.append("%s must be an absolute path or null, not %r" % (where, value))


def _bool(problems, where, value):
    if not isinstance(value, bool):
        problems.append("%s must be true or false, not %r" % (where, value))


def _optional_text(problems, where, value):
    if value is not None and not isinstance(value, str):
        problems.append("%s must be text or null" % where)


def settings_problems(settings):
    """Every problem of a settings dict, as sentences (empty: valid)."""
    if not isinstance(settings, dict):
        return ["the settings are not a JSON object"]
    problems = []
    if settings.get("schema", SETTINGS_SCHEMA) != SETTINGS_SCHEMA:
        problems.append("schema must be %s, not %r" % (SETTINGS_SCHEMA, settings.get("schema")))
    _bool(problems, "setup_done", settings.get("setup_done", False))
    _optional_path(problems, "game_exe", settings.get("game_exe"))
    for key in ("library_dir", "runs_dir"):
        _optional_path(problems, key, settings.get(key))
    blocks = {}
    for key in _SETTINGS_BLOCKS:
        block = settings.get(key, {})
        if not isinstance(block, dict):
            problems.append("%s must be an object" % key)
            block = {}
        blocks[key] = block
    if "backend" in blocks["capture"]:
        _choice(problems, "capture.backend", blocks["capture"]["backend"], CAPTURE_BACKENDS)
    if "check" in blocks["updates"]:
        _bool(problems, "updates.check", blocks["updates"]["check"])
    _optional_text(problems, "updates.last_check_utc", blocks["updates"].get("last_check_utc"))
    if "mode" in blocks["kelvaroq"]:
        _choice(problems, "kelvaroq.mode", blocks["kelvaroq"]["mode"], KELVAROQ_MODES)
    for key in ("install_dir", "data_dir"):
        _optional_path(problems, "kelvaroq." + key, blocks["kelvaroq"].get(key))
    for key in ("save", "profile"):
        _optional_text(problems, key + ".active", blocks[key].get("active"))
    default = blocks["defaults"]
    preset = default.get("preset")
    if preset is not None and (not isinstance(preset, str) or not _PRESET_NAME.match(preset)):
        problems.append("defaults.preset must be a preset name or null, not %r" % (preset,))
    if "zones" in default and (not isinstance(default["zones"], str) or not _ZONES.match(default["zones"])):
        problems.append("defaults.zones must be \"all\" or zone numbers such as \"1,2\", not %r" % (default["zones"],))
    if "repeats" in default:
        repeats = default["repeats"]
        if isinstance(repeats, bool) or not isinstance(repeats, int) or not 1 <= repeats <= MAX_REPEATS:
            problems.append("defaults.repeats must be a whole number from 1 to %d, not %r" % (MAX_REPEATS, repeats))
    for key in ("warm", "kelvaroq_parity"):
        if key in default:
            _bool(problems, "defaults." + key, default[key])
    for key, allowed in (("order", ORDERS), ("provider", PROVIDERS), ("input", INPUTS)):
        if key in default:
            _choice(problems, "defaults." + key, default[key], allowed)
    if "runner_rights" in blocks["advanced"]:
        _choice(problems, "advanced.runner_rights", blocks["advanced"]["runner_rights"], RUNNER_RIGHTS)
    return problems


def _deep_merge(base, override):
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _deep_merge(base[key], value)
        else:
            base[key] = copy.deepcopy(value)
    return base


def only_settings(data):
    """The settings part of a dict (a cfg, or a file with more keys), over the defaults."""
    settings = default_settings()
    for key in SETTINGS_KEYS:
        if key not in data or key == "schema":
            continue
        value = data[key]
        if key == "kelvaroq" and isinstance(value, dict):
            value = {name: value[name] for name in ("mode", "install_dir", "data_dir") if name in value}
        if isinstance(value, dict) and isinstance(settings.get(key), dict):
            _deep_merge(settings[key], value)
        else:
            settings[key] = copy.deepcopy(value)
    if settings.get("game_exe") is None:
        settings["game_exe"] = ""
    return settings


def validate_settings(settings):
    """Raise ConfigError with every problem at once; return the settings."""
    problems = settings_problems(settings)
    if problems:
        raise ConfigError("settings: " + "; ".join(problems))
    return settings


def _read_json(path):
    try:
        with open(path, "r", encoding="utf-8-sig") as handle:
            data = json.load(handle)
    except (OSError, ValueError) as error:
        raise ConfigError("%s: cannot be read as JSON: %s" % (path, error))
    if not isinstance(data, dict):
        raise ConfigError("%s: the top level must be an object" % path)
    return data


def load_settings(path=None):
    """The settings of settings.json (path None: the data root's), over the defaults; the defaults when there is no
    file. Raises ConfigError for a file that is not valid."""
    path = path or paths.settings_path()
    if not os.path.isfile(path):
        return default_settings()
    return validate_settings(only_settings(_read_json(path)))


def save_settings(settings, path=None):
    """Write the settings (only the 7.3.2 keys) to settings.json in one step; returns what was written."""
    path = path or paths.settings_path()
    clean = validate_settings(only_settings(settings))
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    temporary = path + ".tmp"
    with open(temporary, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(clean, handle, indent=1)
        handle.write("\n")
    fileio.replace(temporary, path)
    return clean


def update_settings(partial, path=None):
    """Lay a partial settings dict over the stored settings, check and save them; returns the result
    (PUT /api/settings). Keys outside the settings are refused."""
    if not isinstance(partial, dict):
        raise ConfigError("settings: the change must be a JSON object")
    unknown = sorted(key for key in partial if key not in SETTINGS_KEYS)
    if unknown:
        raise ConfigError("settings: unknown key(s): %s" % ", ".join(unknown))
    current = load_settings(path)
    merged = _deep_merge(copy.deepcopy(current), {key: value for key, value in partial.items() if key != "schema"})
    return save_settings(merged, path)


# ---------------------------------------------------------------- the configuration dict

def repo_dir():
    """The folder holding the rbench package, routes and presets (paths.app_root())."""
    return paths.app_root()


def defaults():
    """The configuration before any file: the default settings, the data root as the work folder, and the keys of
    the old form at their defaults."""
    cfg = default_settings()
    del cfg["schema"]
    cfg["kelvaroq"] = {"mode": "auto", "install_dir": _KELVAROQ_DEFAULTS["install_dir"],
                       "data_dir": _KELVAROQ_DEFAULTS["data_dir"], "game": "1"}
    cfg.update({
        "work_dir": paths.data_root(),
        "presentmon_exe": "",
        "presentmon_sha256": PRESENTMON_SHA256,
        "fake": False,
        # Where setup finds the game's settings profile container (the user's own data; never in the repository).
        "profile_container": "",
        "runners": {},
    })
    return cfg


def _expand(value, where, environ):
    if isinstance(value, str):
        def replace(match):
            name = match.group(1)
            if name not in environ:
                raise ConfigError("%s: environment variable %%%s%% is not set" % (where, name))
            return environ[name]
        return _ENV_REFERENCE.sub(replace, value)
    if isinstance(value, dict):
        return {key: _expand(item, "%s.%s" % (where, key), environ) for key, item in value.items()}
    if isinstance(value, list):
        return [_expand(item, "%s[%d]" % (where, index), environ) for index, item in enumerate(value)]
    return value


def _path(value, where, required=True):
    if value is None and not required:
        return ""
    if not isinstance(value, str):
        raise ConfigError("%s must be a string" % where)
    if not value:
        if required:
            raise ConfigError("%s is empty" % where)
        return ""
    if not os.path.isabs(value):
        raise ConfigError("%s must be an absolute path, not %r" % (where, value))
    return os.path.normpath(value)


def _merge(base, override, where):
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _merge(base[key], value, "%s.%s" % (where, key))
        else:
            base[key] = value
    return base


def presentmon_default(cfg):
    """Where PresentMon is when no file names it: the installed app's tools folder, else <work>\\tools\\presentmon."""
    root = paths.install_root()
    if root is not None:
        return os.path.join(root, "tools", PRESENTMON_NAME)
    return os.path.join(cfg["work_dir"], "tools", "presentmon", PRESENTMON_NAME)


def _validate_kelvaroq(cfg):
    kelvaroq = cfg.get("kelvaroq")
    if not isinstance(kelvaroq, dict):
        raise ConfigError("kelvaroq must be an object")
    for key in kelvaroq:
        if key in _KELVAROQ_TEST_KEYS:
            raise ConfigError("kelvaroq.%s is not a configuration key (the tests' stand-in for the launcher runner uses it); "
                              "remove it" % key)
        if key not in _KELVAROQ_KEYS:
            raise ConfigError("kelvaroq.%s: unknown key (known: %s)" % (key, ", ".join(_KELVAROQ_KEYS)))
    kelvaroq.setdefault("mode", "auto")
    kelvaroq.setdefault("game", "1")
    for key in ("install_dir", "data_dir"):
        kelvaroq[key] = _path(kelvaroq.get(key), "kelvaroq." + key)
    if not isinstance(kelvaroq.get("game"), str) or not kelvaroq["game"]:
        raise ConfigError("kelvaroq.game must be a non-empty string")
    timeout = kelvaroq.get("timeout_s")
    if timeout is not None and (isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0):
        raise ConfigError("kelvaroq.timeout_s must be a number of seconds above 0, or null for the launcher runner's own "
                          "estimate")


def _validate_runners(cfg):
    runners = cfg.get("runners")
    if not isinstance(runners, dict):
        raise ConfigError("runners must be an object")
    for name, entry in runners.items():
        where = "runners." + str(name)
        if name not in RUNNER_NAMES:
            raise ConfigError("%s: unknown runner (known: %s; other runners come from the runner library)"
                              % (where, ", ".join(RUNNER_NAMES)))
        if not isinstance(entry, dict):
            raise ConfigError("%s must be an object" % where)
        for key in entry:
            if key not in _RUNNER_KEYS:
                raise ConfigError("%s.%s: unknown key (known: %s)" % (where, key, ", ".join(_RUNNER_KEYS)))
        for key, required in _RUNNER_KEYS.items():
            if key in entry or required:
                entry[key] = _path(entry.get(key, ""), "%s.%s" % (where, key), required=required)
        if not entry["exe"].lower().endswith(".exe"):
            raise ConfigError("%s.exe must name an .exe file" % where)


def validate(cfg):
    """Check types and shapes, normalise paths in place, return cfg."""
    unknown = sorted(key for key in cfg if key not in _TOP_KEYS and not key.startswith("_"))
    cfg["_unknown_keys"] = unknown
    if not isinstance(cfg.get("fake"), bool):
        raise ConfigError("fake must be true or false")
    cfg["work_dir"] = _path(cfg.get("work_dir"), "work_dir")
    cfg["game_exe"] = _path(cfg.get("game_exe"), "game_exe", required=False)
    for key in ("library_dir", "runs_dir"):
        cfg[key] = _path(cfg.get(key), key, required=False) or None
    cfg["presentmon_exe"] = _path(cfg.get("presentmon_exe"), "presentmon_exe", required=False)
    if not cfg["presentmon_exe"]:
        cfg["presentmon_exe"] = presentmon_default(cfg)
    digest = cfg.get("presentmon_sha256")
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9A-Fa-f]{64}", digest):
        raise ConfigError("presentmon_sha256 must be 64 hexadecimal digits")
    cfg["presentmon_sha256"] = digest.upper()
    cfg["profile_container"] = _path(cfg.get("profile_container", ""), "profile_container", required=False)
    if cfg.get("vise") is not None and not isinstance(cfg["vise"], dict):
        raise ConfigError("vise must be an object")
    for key in _SETTINGS_BLOCKS:
        if key == "kelvaroq":
            continue
        block = cfg.get(key)
        if block is None:
            cfg[key] = copy.deepcopy(default_settings()[key])
        elif isinstance(block, dict):
            cfg[key] = _deep_merge(copy.deepcopy(default_settings()[key]), block)
    cfg.setdefault("setup_done", False)
    _validate_kelvaroq(cfg)
    problems = settings_problems(only_settings(cfg))
    if problems:
        raise ConfigError("; ".join(problems))
    _validate_runners(cfg)
    return cfg


def _settings_over_defaults(cfg, loaded):
    """Lay a loaded file over the defaults (null Kelvaroq folders of a settings file mean the default ones)."""
    loaded = copy.deepcopy(loaded)
    loaded.pop("schema", None)
    kelvaroq = loaded.get("kelvaroq")
    if isinstance(kelvaroq, dict):
        for key in ("install_dir", "data_dir"):
            if key in kelvaroq and kelvaroq[key] in (None, ""):
                del kelvaroq[key]
    if "game_exe" in loaded and loaded["game_exe"] is None:
        loaded["game_exe"] = ""
    return _merge(cfg, loaded, "config")


def load_config(path=None, environ=None):
    """The configuration as a dict: defaults, overridden by a file.

    path None means the file named by the environment variable RBENCH_CONFIG, else the data root's settings.json
    when it exists, else the defaults alone. A path that is given must exist."""
    environ = os.environ if environ is None else environ
    explicit = path is not None
    if path is None:
        path = environ.get(CONFIG_ENV) or None
        explicit = path is not None
    cfg = defaults()
    cfg["work_dir"] = paths.data_root(environ)
    if path is None:
        path = paths.settings_path(cfg)
    loaded = None
    if os.path.isfile(path):
        loaded = _read_json(path)
        _settings_over_defaults(cfg, loaded)
    elif explicit:
        raise ConfigError("%s: no such file" % path)
    cfg = _expand(cfg, "config", environ)
    validate(cfg)
    cfg["_path"] = path if loaded is not None else None
    # Where Settings saves: the settings file that was read or would be read; a configuration file of the old form
    # is never written.
    old_form = loaded is not None and loaded.get("schema") != SETTINGS_SCHEMA
    cfg["_settings_path"] = None if old_form else path
    return cfg


def ensure_data_root(cfg, environ=None):
    """Create the data root when cfg works in it (the app's default: settings.json there or no file at all), so that
    the first run, job or play of a fresh install finds its folder. A work_dir named by a configuration file is never
    created here (preflight names it when it is missing). Returns the folder made or found, else None."""
    root = paths.data_root(environ)
    work = (cfg or {}).get("work_dir") or ""
    if not work or os.path.normcase(os.path.abspath(work)) != os.path.normcase(root):
        return None
    os.makedirs(root, exist_ok=True)
    return root


def save_cfg_settings(cfg, partial=None):
    """Save the settings part of cfg (with a partial change laid over it) where cfg came from; returns the saved
    settings and updates cfg. ConfigError when cfg came from a configuration file of the old form."""
    target = cfg.get("_settings_path")
    if not target:
        raise ConfigError("this configuration came from a file of the old form (%s); its settings are not saved"
                          % cfg.get("_path"))
    settings = settings_of(cfg)
    if partial:
        unknown = sorted(key for key in partial if key not in SETTINGS_KEYS)
        if unknown:
            raise ConfigError("settings: unknown key(s): %s" % ", ".join(unknown))
        _deep_merge(settings, {key: value for key, value in partial.items() if key != "schema"})
    saved = save_settings(settings, target)
    for key in SETTINGS_KEYS:
        if key == "schema":
            continue
        if key == "kelvaroq":
            cfg["kelvaroq"]["mode"] = saved["kelvaroq"]["mode"]
            for name in ("install_dir", "data_dir"):
                if saved["kelvaroq"][name]:
                    cfg["kelvaroq"][name] = saved["kelvaroq"][name]
            continue
        cfg[key] = copy.deepcopy(saved[key])
    return saved


def settings_of(cfg):
    """The settings part of a configuration (what GET /api/settings answers); Kelvaroq's default folders as null."""
    settings = only_settings(cfg)
    kelvaroq = settings["kelvaroq"]
    for key in ("install_dir", "data_dir"):
        try:
            default = os.path.normpath(_expand(_KELVAROQ_DEFAULTS[key], "kelvaroq." + key, os.environ))
        except ConfigError:
            default = None
        if kelvaroq.get(key) and default and os.path.normcase(kelvaroq[key]) == os.path.normcase(default):
            kelvaroq[key] = None
    for key in ("library_dir", "runs_dir"):
        settings[key] = settings.get(key) or None
    return settings


def runner_config(cfg, runner):
    """The entry of a runner of an old configuration file; ConfigError when it is missing."""
    entry = cfg.get("runners", {}).get(runner)
    if not entry:
        raise ConfigError("runners.%s is not configured (runners come from the runner library; a configuration "
                          "file of the old form names them as runners.%s.exe and runners.%s.cache_dir)"
                          % (runner, runner, runner))
    return entry


def runs_dir(cfg):
    return paths.runs_dir(cfg)


def hosts_dir(cfg):
    """The host folders of the runners of an old configuration file and of fake runs (a library runner has its own
    under the library)."""
    return os.path.join(cfg["work_dir"], "hosts")


def vendor_dir(cfg):
    return paths.vendor_dir(cfg)
