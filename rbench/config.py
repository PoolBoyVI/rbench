"""Configuration: built-in defaults, overridden by config.local.json.

Every machine path the tool uses comes from here. String values may hold
%NAME% environment references, which are expanded on load.
"""
import copy
import json
import os
import re

RUNNER_NAMES = ("vodka", "kovak", "yotikz")
PRESENTMON_NAME = "PresentMon-2.6.1-x64.exe"
PRESENTMON_SHA256 = "809C339627136CB618B1C702A330045614D90BED42A9A4C74F0D817D8142845A"
CONFIG_ENV = "RBENCH_CONFIG"

_ENV_REFERENCE = re.compile(r"%([A-Za-z_][A-Za-z0-9_()]*)%")
_RUNNER_KEYS = {"exe": True, "cache_dir": True, "shader_replace": False, "source_dir": False}
_KELVAROQ_KEYS = ("install_dir", "data_dir", "game", "timeout_s")
# Keys the Kelvaroq adapter reads that only its tests set: "cli" replaces the program that is started and
# "engine_exe" the engine's process name. A configuration file that names them is refused.
_KELVAROQ_TEST_KEYS = ("cli", "engine_exe")
_TOP_KEYS = ("work_dir", "game_exe", "presentmon_exe", "presentmon_sha256", "fake", "kelvaroq", "runners",
             "profile_container", "vise")


class ConfigError(Exception):
    pass


def repo_dir():
    """The repository folder (the folder that holds bench.py)."""
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def default_config_path():
    return os.path.join(repo_dir(), "config.local.json")


def defaults():
    """The built-in defaults. The work folder defaults to the folder that
    holds the repository; PresentMon to its place inside the work folder."""
    return {
        "work_dir": os.path.dirname(repo_dir()),
        "game_exe": "",
        "presentmon_exe": "",
        "presentmon_sha256": PRESENTMON_SHA256,
        "fake": False,
        # Where setup finds the game's settings profile container (the user's own
        # data; never in the repository). Empty: not configured, and doctor says so.
        "profile_container": "",
        "kelvaroq": {
            "install_dir": "%LOCALAPPDATA%\\Programs\\Kelvaroq",
            "data_dir": "%APPDATA%\\Kelvaroq",
            "game": "1",
        },
        "runners": {},
    }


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


def validate(cfg):
    """Check types and shapes, normalise paths in place, return cfg."""
    unknown = sorted(key for key in cfg if key not in _TOP_KEYS and not key.startswith("_"))
    cfg["_unknown_keys"] = unknown
    if not isinstance(cfg.get("fake"), bool):
        raise ConfigError("fake must be true or false")
    cfg["work_dir"] = _path(cfg.get("work_dir"), "work_dir")
    cfg["game_exe"] = _path(cfg.get("game_exe"), "game_exe", required=False)
    cfg["presentmon_exe"] = _path(cfg.get("presentmon_exe"), "presentmon_exe", required=False)
    if not cfg["presentmon_exe"]:
        cfg["presentmon_exe"] = os.path.join(cfg["work_dir"], "tools", "presentmon", PRESENTMON_NAME)
    digest = cfg.get("presentmon_sha256")
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9A-Fa-f]{64}", digest):
        raise ConfigError("presentmon_sha256 must be 64 hexadecimal digits")
    cfg["presentmon_sha256"] = digest.upper()
    cfg["profile_container"] = _path(cfg.get("profile_container", ""), "profile_container", required=False)
    if cfg.get("vise") is not None and not isinstance(cfg["vise"], dict):
        raise ConfigError("vise must be an object")

    kelvaroq = cfg.get("kelvaroq")
    if not isinstance(kelvaroq, dict):
        raise ConfigError("kelvaroq must be an object")
    for key in ("install_dir", "data_dir"):
        kelvaroq[key] = _path(kelvaroq.get(key), "kelvaroq." + key)
    if not isinstance(kelvaroq.get("game"), str) or not kelvaroq["game"]:
        raise ConfigError("kelvaroq.game must be a non-empty string")
    for key in kelvaroq:
        if key in _KELVAROQ_TEST_KEYS:
            raise ConfigError("kelvaroq.%s is not a configuration key (the tests' stand-in for Kelvaroq uses it); "
                              "remove it" % key)
        if key not in _KELVAROQ_KEYS:
            raise ConfigError("kelvaroq.%s: unknown key (known: %s)" % (key, ", ".join(_KELVAROQ_KEYS)))
    timeout = kelvaroq.get("timeout_s")
    if timeout is not None and (isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0):
        raise ConfigError("kelvaroq.timeout_s must be a number of seconds above 0, or null for Kelvaroq's own "
                          "estimate")

    runners = cfg.get("runners")
    if not isinstance(runners, dict):
        raise ConfigError("runners must be an object")
    for name, entry in runners.items():
        where = "runners." + str(name)
        if name not in RUNNER_NAMES:
            raise ConfigError("%s: unknown runner (known: %s)" % (where, ", ".join(RUNNER_NAMES)))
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
    return cfg


def load_config(path=None, environ=None):
    """The configuration as a dict: defaults, overridden by the file.

    path None means the file named by the environment variable RBENCH_CONFIG,
    else config.local.json in the repository when it exists, else the
    defaults alone. A path that is given must exist."""
    environ = os.environ if environ is None else environ
    explicit = path is not None
    if path is None:
        path = environ.get(CONFIG_ENV) or None
        explicit = path is not None
    if path is None:
        path = default_config_path()
    cfg = defaults()
    loaded = None
    if os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8-sig") as handle:
                loaded = json.load(handle)
        except (OSError, ValueError) as error:
            raise ConfigError("%s: cannot be read as JSON: %s" % (path, error))
        if not isinstance(loaded, dict):
            raise ConfigError("%s: the top level must be an object" % path)
        _merge(cfg, copy.deepcopy(loaded), "config")
    elif explicit:
        raise ConfigError("%s: no such file" % path)
    cfg = _expand(cfg, "config", environ)
    validate(cfg)
    cfg["_path"] = path if loaded is not None else None
    return cfg


def runner_config(cfg, runner):
    """The configured entry of a source runner; ConfigError when it is missing."""
    entry = cfg.get("runners", {}).get(runner)
    if not entry:
        raise ConfigError("runners.%s is not configured (see config.example.json)" % runner)
    return entry


def runs_dir(cfg):
    return os.path.join(cfg["work_dir"], "runs")


def hosts_dir(cfg):
    return os.path.join(cfg["work_dir"], "hosts")


def vendor_dir(cfg):
    return os.path.join(cfg["work_dir"], "vendor")
