# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""The app's local HTTP API (design 7.3.9): every route the page may call, and what each one does.

ROUTES is the contract: one entry per row of the design's table (method, path pattern, handler). server.py serves
them on 127.0.0.1 (security, static files, the event stream); this module only answers: Api.handle(method, path,
query, body) -> Response. The page may call nothing else (WP-H checks its calls against ROUTES).

Long actions answer {"task": id} at once and report through the task_* events (tasks.py); every task can be
cancelled (POST /api/tasks/<id>/cancel). A job is started with POST /api/jobs and followed on GET /api/events.

Errors are {"error": {"code", "message", ...}} with the status of their code:

    busy 409   not_found 404   refused 403   invalid 400   elevation_declined 403   internal 500

Fake mode (cfg["fake"], tools/dev_server.py --fake): runs use the fake runner, the capture is synthetic, and the
actions that would reach the network, start a toolchain or ask for administrator rights (GitHub releases and
source plans, release downloads, source builds, runtime, VISE and VIrage downloads, the NVIDIA profile, the update
checks) are simulated: they report progress, can be cancelled and change nothing. The load check of VIrage's
flight file loads nothing and says so, and a runner's own launcher is made ready and not started. Everything local (the
library, runs, compare, the Advanced page's routes, exports, settings, snapshots, data moves, Play once with the fake
runner) is real.
"""
import contextlib
import datetime
import json
import os
import re
import threading
import time
import urllib.parse

from . import __version__, config, events, hostbridge, paths, tasks

LICENCE = "GPL-3.0-or-later"
ERROR_STATUS = {"busy": 409, "not_found": 404, "refused": 403, "invalid": 400, "elevation_declined": 403,
                "internal": 500}
MAX_BODY_BYTES = 1024 * 1024
GPU_TTL_S = 300.0
CAPTURE_TTL_S = 10.0
UPDATE_CHECK_EVERY_S = 24 * 3600
RUNNER_UPDATE_EVERY_S = 6 * 3600
DATA_COPIED = "%s is not possible while your data is copied to another folder. Try again when that is done."
# Tasks that may not run beside a job, and a job not beside them (design 2.1: task threads never during a run).
HEAVY_TASKS = ("download", "unpack", "build", "runtimes", "move", "vise", "play", "nvprofile", "timed", "updates",
               "launcher")
# The bundled parts the About screen lists (licence as the design's NOTICE gives it; versions from the pins).
ABOUT_COMPONENTS = (
    ("python_embed", "CPython (embeddable)", "PSF-2.0"),
    ("webview2_nuget", "WebView2 loader", "Microsoft WebView2 SDK licence"),
    ("webview2_bootstrapper", "WebView2 Evergreen bootstrapper (installer only)", "Microsoft WebView2 distribution terms"),
    ("presentmon", "PresentMon", "MIT"),
    ("hook_pack", "Hook pack (ScriptHook VI, MinHook, Dear ImGui, Zydis, Zycore, VIrage flight plugin)",
     "GPL-3.0-or-later, BSD-2-Clause, MIT, CC BY 4.0 (native names)"),
    ("vise", "VISE (downloaded on request)", "MIT"),
    ("virage", "VIrage flight file (downloaded on request)",
     "GPL-3.0-or-later, MIT (windows-sys), CC BY 4.0 (native addresses)"),
)

# ---------------------------------------------------------------- the contract (design 7.3.9)

ROUTES = (
    ("GET", "/api/state", "state"),
    ("GET", "/api/setup", "setup_steps"),
    ("POST", "/api/setup/<step>", "setup_act"),
    ("GET", "/api/readiness", "readiness"),
    ("GET", "/api/runners", "runners_list"),
    ("GET", "/api/runners/running", "runners_running"),
    ("GET", "/api/runners/leftovers", "runners_leftovers"),
    ("GET", "/api/runners/caches", "runners_caches"),
    ("POST", "/api/runners/inspect", "runners_inspect"),
    ("POST", "/api/runners", "runners_add"),
    ("POST", "/api/runners/check-updates", "runners_check_updates"),
    ("GET", "/api/github/releases", "github_releases"),
    ("GET", "/api/github/file-hosts", "github_file_hosts"),
    ("GET", "/api/github/projects", "github_projects"),
    ("POST", "/api/github/source-plan", "github_source_plan"),
    ("GET", "/api/lab/builds", "lab_builds"),
    ("POST", "/api/runners/<id>/update", "runner_update"),
    ("PUT", "/api/runners/<id>", "runner_put"),
    ("DELETE", "/api/runners/<id>/builds/<key>", "runner_remove_build"),
    ("DELETE", "/api/runners/<id>/leftover", "runner_remove_leftover"),
    ("DELETE", "/api/runners/<id>", "runner_remove"),
    ("POST", "/api/runners/<id>/open-folder", "runner_open_folder"),
    ("POST", "/api/runners/<id>/clear-cache", "runner_clear_cache"),
    ("POST", "/api/runners/<id>/builds/<key>/nvprofile", "runner_nvprofile"),
    ("POST", "/api/runners/<id>/play", "runner_play"),
    ("GET", "/api/runners/<id>/playthrough", "runner_playthrough"),
    ("POST", "/api/runners/<id>/playthrough", "runner_playthrough_act"),
    ("POST", "/api/runners/<id>/launcher", "runner_launcher"),
    ("GET", "/api/tasks", "tasks_list"),
    ("POST", "/api/tasks/<id>/cancel", "task_cancel"),
    ("GET", "/api/own-settings", "own_settings"),
    ("POST", "/api/jobs/plan", "jobs_plan"),
    ("POST", "/api/jobs", "jobs_start"),
    ("GET", "/api/jobs/current", "jobs_current"),
    ("POST", "/api/jobs/current/stop", "jobs_stop"),
    ("GET", "/api/timed", "timed_targets"),
    ("POST", "/api/timed", "timed_start"),
    ("GET", "/api/events", "events"),
    ("GET", "/api/runs", "runs_list"),
    ("GET", "/api/runs/<id>", "run_detail"),
    ("GET", "/api/runs/<id>/checks", "run_checks"),
    ("GET", "/api/runs/<id>/frames", "run_frames"),
    ("GET", "/api/runs/<id>/histogram", "run_histogram"),
    ("GET", "/api/runs/<id>/report.md", "run_report"),
    ("GET", "/api/runs/<id>/screenshots/<name>", "run_screenshot"),
    ("PUT", "/api/runs/<id>", "run_label"),
    ("POST", "/api/runs/<id>/open-folder", "run_open_folder"),
    ("POST", "/api/runs/<id>/export", "run_export"),
    ("POST", "/api/compare", "compare"),
    ("POST", "/api/compare/export", "compare_export"),
    ("GET", "/api/advanced/columns", "advanced_columns"),
    ("POST", "/api/advanced/table", "advanced_table"),
    ("POST", "/api/advanced/read", "advanced_read"),
    ("GET", "/api/advanced/runs/<id>", "advanced_run"),
    ("GET", "/api/advanced/runs/<id>/candles", "advanced_candles"),
    ("GET", "/api/advanced/runs/<id>/frames", "advanced_frames"),
    ("GET", "/api/advanced/runs/<id>/marks", "advanced_marks"),
    ("POST", "/api/advanced/overlay", "advanced_overlay"),
    ("GET", "/api/advanced/page", "advanced_page_get"),
    ("PUT", "/api/advanced/page", "advanced_page_put"),
    ("GET", "/api/advanced/live", "advanced_live"),
    ("GET", "/api/settings", "settings_get"),
    ("PUT", "/api/settings", "settings_put"),
    ("POST", "/api/data/move", "data_move"),
    ("GET", "/api/runtimes", "runtimes_status"),
    ("POST", "/api/runtimes/install", "runtimes_install"),
    ("POST", "/api/runtimes/verify", "runtimes_verify"),
    ("GET", "/api/hook", "hook"),
    ("POST", "/api/hook/verify", "hook_verify"),
    ("GET", "/api/vise", "vise"),
    ("POST", "/api/vise/install", "vise_install"),
    ("GET", "/api/virage", "virage"),
    ("POST", "/api/virage/install", "virage_install"),
    ("POST", "/api/virage/check", "virage_check"),
    ("POST", "/api/dialog/file", "dialog_file"),
    ("POST", "/api/dialog/folder", "dialog_folder"),
    ("GET", "/api/update", "update"),
    ("POST", "/api/update/install", "update_install"),
    ("GET", "/api/capture", "capture_status"),
    ("POST", "/api/capture/test", "capture_test"),
    ("POST", "/api/capture/cleanup", "capture_cleanup"),
    ("POST", "/api/logs/open", "logs_open"),
    ("GET", "/api/diagnostics", "diagnostics"),
    ("GET", "/api/about", "about"),
    ("POST", "/api/about/open", "about_open"),
)
# Served by server.py itself (a stream, not one answer).
STREAM_ROUTES = ("events",)


def _compile(pattern):
    parts = []
    for piece in re.split(r"(<[a-z]+>)", pattern):
        if piece.startswith("<") and piece.endswith(">"):
            parts.append("(?P<%s>[^/]+)" % piece[1:-1])
        else:
            parts.append(re.escape(piece))
    return re.compile("^" + "".join(parts) + "$")


_COMPILED = [(method, _compile(pattern), pattern, name) for method, pattern, name in ROUTES]


def match(method, path):
    """(route name, parameters, pattern) for a request, or raises ApiError (404 unknown path, 400 wrong method)."""
    allowed = []
    for route_method, rx, pattern, name in _COMPILED:
        found = rx.match(path)
        if found is None:
            continue
        if route_method == method:
            return name, {key: urllib.parse.unquote(value) for key, value in found.groupdict().items()}, pattern
        allowed.append(route_method)
    if allowed:
        raise ApiError("invalid", "%s is not allowed on %s (allowed: %s)" % (method, path, ", ".join(sorted(
            set(allowed)))), status=405, allow=sorted(set(allowed)))
    raise ApiError("not_found", "no such route: %s %s" % (method, path))


# ---------------------------------------------------------------- answers and errors

class ApiError(Exception):
    """An answer that is an error: code (busy, not_found, refused, invalid, elevation_declined, internal), a plain
    sentence, and extra fields for the page (a plan, a URL, ...)."""

    def __init__(self, code, message, status=None, **extra):
        Exception.__init__(self, message)
        self.code = code
        self.message = message
        self.status = status or ERROR_STATUS.get(code, 500)
        self.extra = extra

    def body(self):
        error = {"code": self.code, "message": self.message}
        error.update({key: value for key, value in self.extra.items() if key != "allow"})
        return {"error": error}


# The errors a run's own files raise when one of them holds a thing of the wrong kind: a list where a number
# belongs, a whole number of 400 digits, an infinity. These kinds and no others (and none of their subclasses: a
# UsageError is the request's fault and says so itself), so that a fault of rbench's own code (a missing name, a
# missing key) is still answered as one and seen in tests.
ODD_DATA_ERRORS = (TypeError, ValueError, OverflowError)
ODD_RUN = "A file of %s holds something rbench cannot use, so %s (logs\\api.log says what)."
NO_FRAMES_SHOWN = "its frames cannot be shown"
NO_FRAMES_READ = "its frames cannot be read"


class OddRun(ApiError):
    """A route of one run met such a file: one plain sentence for the page, which shows it in the chart's place.
    `unusable` tells the page that the run is there (404 alone would be a run that is gone). cause, the error
    itself, names files and values: it goes to logs\\api.log only."""

    def __init__(self, whose, what, cause):
        ApiError.__init__(self, "not_found", ODD_RUN % (whose, what), unusable=True)
        self.cause = cause


@contextlib.contextmanager
def _own_files(what, whose="this run"):
    """Around the work on one run's own files. Run folders can come from other people. what: the half sentence
    that says what cannot be shown; whose: the run in words, where the request names several."""
    try:
        yield
    except ODD_DATA_ERRORS as error:
        if type(error) not in ODD_DATA_ERRORS:
            raise
        raise OddRun(whose, what, error)


class Response:
    """What a route answers: a status, a JSON-able value (or text with content_type), extra headers."""

    def __init__(self, data, status=200, content_type="application/json; charset=utf-8", headers=None):
        self.data = data
        self.status = status
        self.content_type = content_type
        self.headers = dict(headers or {})

    def payload(self):
        if isinstance(self.data, (bytes, bytearray)):
            return bytes(self.data)
        if self.content_type.startswith("application/json"):
            try:
                text = json.dumps(self.data, ensure_ascii=False, default=str, allow_nan=False)
            except ValueError:
                # A run's file can hold NaN or an infinity (Python's reader takes 1e999) and hand it on to an
                # answer. No browser reads an answer with such a number: the page would wait for ever.
                text = json.dumps(_without_nan(self.data), ensure_ascii=False, default=str, allow_nan=False)
            return (text + "\n").encode("utf-8")
        return str(self.data).encode("utf-8")


def _without_nan(value, depth=0):
    """An answer with null in the place of every number that is NaN or an infinity. Walked only when the plain
    writing was refused, so an ordinary answer pays nothing for it."""
    if isinstance(value, float):
        return value if value == value and value not in (float("inf"), float("-inf")) else None
    if depth > 200:
        return value
    if isinstance(value, dict):
        return {(str(key) if isinstance(key, float) else key): _without_nan(item, depth + 1)
                for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_without_nan(item, depth + 1) for item in value]
    return value


def _module(name):
    import importlib
    return importlib.import_module("rbench." + name)


def _optional(name):
    """A module of another package that may not be part of this build yet (J's pins, updates), or None."""
    try:
        return _module(name)
    except ImportError:
        return None


def translate(error):
    """The ApiError for an engine exception (each package's errors carry their own plain sentence)."""
    if isinstance(error, ApiError):
        return error
    name = type(error).__name__
    names = {cls.__name__ for cls in type(error).__mro__}
    code = getattr(error, "code", None)
    if "SetupError" in names or "LibraryError" in names:
        extra = dict(getattr(error, "extra", {}) or {})
        if "Ambiguous" in names:
            extra["choices"] = getattr(error, "choices", [])
        return ApiError(code if code in ERROR_STATUS else "invalid", str(error), **extra)
    if "ElevationDeclined" in names:
        return ApiError("elevation_declined", "the administrator prompt was declined")
    if name == "Busy":
        return ApiError("busy", str(error))
    if name == "Refused":
        plan = getattr(error, "plan", None)
        return ApiError("refused", str(error), **({"plan": plan} if plan is not None else {}))
    if name in ("UsageError", "ConfigError", "BadRepo", "LabelError", "PinError", "ValueError"):
        message = str(error)
        if name == "LabelError" and "still being written" in message:
            return ApiError("busy", message)
        if name == "ConfigError" and "old form" in message:
            return ApiError("refused", message)
        return ApiError("invalid", message)
    if name in ("SeriesError", "UnknownRunner", "UnknownBuild", "NotFound") or isinstance(error, KeyError):
        text = error.args[0] if isinstance(error, KeyError) and error.args else str(error)
        return ApiError("not_found", str(text))
    if name == "RateLimited":
        return ApiError("busy", str(error), reset_utc=getattr(error, "reset_utc", None))
    if "GitHubError" in names or "FetchError" in names:
        return ApiError("refused", str(error), **(getattr(error, "extra", None) or {}))
    if name == "TimedRefused":
        return ApiError(code if code in ERROR_STATUS else "refused", str(error))
    if name in ("PlayRefused", "SaveError", "VendorError", "HookPackError", "VirageError"):
        return ApiError("refused", str(error))
    return ApiError("internal", "%s: %s" % (name, error))


def _need_dict(body, what="the request"):
    if body is None:
        return {}
    if not isinstance(body, dict):
        raise ApiError("invalid", "%s must be a JSON object" % what)
    return body


def _text(body, key, required=True):
    value = body.get(key)
    if value is None and not required:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ApiError("invalid", "%s must be given as text" % key)
    return value.strip()


def _hosts(body):
    """The hosts the user agreed to for a download from another site than GitHub (hosts), or None. Every one is the
    plain name of a public host; the download uses no other."""
    hosts = body.get("hosts")
    if hosts is None:
        return None
    if not isinstance(hosts, list) or not all(_module("github").public_host(host) for host in hosts):
        raise ApiError("invalid", "hosts must be a list of the names of public hosts")
    return hosts


def _told(body):
    """Which of rbench's copies of a launcher the page has said that go to the Recycle Bin (launchers._goes)."""
    return [key for key in ("copy", "older") if _flag(body.get(key))]


def _optional_text(body, key):
    """The stripped text of an optional field, else None (missing, empty or not text)."""
    value = body.get(key)
    return (value.strip() or None) if isinstance(value, str) else None


def _flag(value):
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in ("1", "true", "yes", "on")


def _finite(value):
    """A number of a request's body as a float, or None when it is none a figure can be worked out with: true or
    false, NaN or an infinity (the JSON reader lets both through), a whole number too large for a float."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if number == number and number not in (float("inf"), float("-inf")) else None


def _run_json(folder):
    """run.json of a run folder as a dict; {} when it cannot be read."""
    try:
        with open(os.path.join(folder, "run.json"), "rb") as handle:
            run = json.loads(handle.read().decode("utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return run if isinstance(run, dict) else {}


def _capture_started(folder):
    """The counter stamp at which a run's frame capture started, as run.json has it: the zero of a whole flight."""
    timeline = _run_json(folder).get("timeline_qpc")
    return timeline.get("capture_started") if isinstance(timeline, dict) else None


# ---------------------------------------------------------------- fake mode stand-ins

def fake_releases(repo, include_pre=False):
    """The releases of a repository as list_releases answers them, constructed (fake mode)."""
    github = _module("github")
    page = github.address(repo)
    releases = [
        {"tag": "v1.3.0-rc2", "name": "v1.3.0-rc2", "date": "2026-02-08T09:00:00Z", "prerelease": True},
        {"tag": "v1.3.0-rc1", "name": "v1.3.0-rc1", "date": "2026-02-01T09:00:00Z", "prerelease": True},
        {"tag": "v1.2.0", "name": "v1.2.0", "date": "2026-01-20T09:00:00Z", "prerelease": False},
        {"tag": "v1.1.0", "name": "v1.1.0", "date": "2026-01-05T09:00:00Z", "prerelease": False},
    ]
    entries = []
    for release in releases:
        if release["prerelease"] and not include_pre:
            continue
        entry = dict(release, asset={"name": "runner-%s-windows-x64.zip" % release["tag"], "size": 41943040,
                                     "checks": ["github-digest", "SHA256SUMS.txt"]},
                     choices=[], reason=None, elsewhere=None, in_library=[],
                     html_url="%s/releases/tag/%s" % (page, release["tag"]), replaced=False, note=None)
        if release["tag"] == "v1.3.0-rc2":
            # Two Windows builds of equal standing: the page lets the user pick one (sent as asset).
            entry.update(asset=None, choices=[{"name": "runner-%s-windows-x64-%s.zip" % (release["tag"], flavour),
                                               "size": 41943040, "checks": ["github-digest"]}
                                              for flavour in ("avx2", "sse4")])
        elif release["tag"] == "v1.3.0-rc1":
            entry.update(asset=None, reason="this release has no Windows build (it offers runner-linux-x64.tar.gz "
                                            "only); build it from source instead")
        entries.append(entry)
    owner, _, name = github.path_of(repo).partition("/")
    return {"repo": repo, "repo_info": {"repo": repo, "owner": owner, "name": name,
                                        "description": "constructed repository (fake mode)",
                                        "html_url": page, "default_branch": "main",
                                        "license": "GPL-3.0", "license_name": "GNU General Public License v3.0",
                                        "archived": False, "disabled": False, "private": False, "fork": False,
                                        "created_utc": "2025-06-01T00:00:00Z", "pushed_utc": "2026-02-01T09:00:00Z",
                                        "stars": 0},
            "runner": None, "releases": entries, "note": None, "fake": True}


def fake_projects(host, words="", sort="updated", page=1, _word=""):
    """A page of the projects of a site as github.projects answers it, constructed (fake mode)."""
    from . import forge
    names, start = ("alder", "birch", "spruce", "rowan", "juniper"), datetime.datetime(2026, 2, 1, 9)
    made = []
    for i in range(130):
        name = "example-%s/%s-%d" % ("abcdefg"[i % 7], names[i % 5], i + 1)
        made.append({"repo": "%s/%s" % (host, name), "address": "https://%s/%s" % (host, name), "name": name,
                     "about": "" if i % 9 == 4 else "A constructed project (fake mode).", "stars": i * 37 % 90,
                     "updated_utc": (start - datetime.timedelta(hours=7 * i)).isoformat() + "Z",
                     "releases": 0 if i % 3 == 1 else i % 8 + 1, "fork": i % 3 == 1, "copy": i % 11 == 3,
                     "archived": i % 13 == 5})
    words = words.lower().split()
    found = [item for item in made if all(word in item["name"] + item["about"].lower() for word in words)]
    found.sort(key=lambda item: item["name"] if sort == "name" else item[{"updated": "updated_utc"}.get(sort, sort)],
               reverse=sort != "name")
    part = found[(page - 1) * forge.PROJECTS_PAGE:page * forge.PROJECTS_PAGE]
    return {"site": host, "word": " ".join(words), "projects": part, "read": len(part), "total": len(found),
            "more": page * forge.PROJECTS_PAGE < len(found), "fake": True}


FAKE_UPDATES = "Fake mode: rbench asks GitHub nothing, so it does not know whether there are updates."
FAKE_LAUNCHER = "Fake mode: %s would start now. Nothing was started."


def app_update_checked_recently(cfg, now=None):
    """True when the settings' updates.last_check_utc (events.utc_now's form) is less than UPDATE_CHECK_EVERY_S
    old: the app's start then asks GitHub nothing (the check's own 24-hour memory ends with the process)."""
    stamp = ((cfg or {}).get("updates") or {}).get("last_check_utc")
    if not isinstance(stamp, str) or not stamp:
        return False
    try:
        when = datetime.datetime.strptime(stamp.rstrip("Z").split(".")[0], "%Y-%m-%dT%H:%M:%S").replace(
            tzinfo=datetime.timezone.utc)
    except ValueError:
        return False
    now = now or datetime.datetime.now(datetime.timezone.utc)
    age = (now - when).total_seconds()
    return 0 <= age < UPDATE_CHECK_EVERY_S


def fake_source_plan(repo, ref=None):
    """A source plan as library.plan_source answers it (source_build.plan: commands as [{step, argv, cwd, network,
    text}], env, notice), constructed (fake mode)."""
    github = _module("github")
    commit = "0123456789abcdef0123456789abcdef01234567"
    name = github.name_of(repo) or "runner"
    package = re.sub(r"[^a-z0-9_-]", "", name.lower()) or "runner"
    flags = {"rustflags": "-C target-cpu=x86-64-v3", "lto": "fat", "codegen_units": 1}
    steps = [("clone", ["git", "clone", "--filter=blob:none", "--no-checkout",
                        "%s.git" % github.address(repo), "source"], None, True),
             ("checkout", ["git", "-C", "source", "checkout", "--force", "--detach", commit], None, True),
             ("verify", ["git", "-C", "source", "rev-parse", "HEAD"], None, False),
             ("fetch-crates", ["cargo", "fetch", "--locked"], "source", True),
             ("build", ["cargo", "build", "--release", "--locked", "--offline", "-p", package, "--target",
                        "x86_64-pc-windows-msvc"], "source", False)]
    commands = [{"step": step, "argv": argv, "cwd": cwd, "network": network, "text": " ".join(argv)}
                for step, argv, cwd, network in steps]
    env = {"CARGO_TARGET_DIR": "target", "RUSTFLAGS": flags["rustflags"], "CARGO_PROFILE_RELEASE_LTO": flags["lto"],
           "CARGO_PROFILE_RELEASE_CODEGEN_UNITS": str(flags["codegen_units"]), "RUSTUP_AUTO_INSTALL": "0"}
    return {"schema": "rbench-source-plan-1", "repo": repo, "ref": ref or "v1.2.0", "ref_kind": "tag",
            "commit": commit, "package": package, "bin": package, "build_rs": "%s/build.rs" % package,
            "build_id_env": None, "toolchain": "1.90.0", "toolchain_installed": True, "crates": 250,
            "flags": flags, "flags_hash": "abc123", "key": "src-%s-abc123" % commit[:12], "runner": None,
            "runner_exists": False, "commands": commands, "env": env, "notice": _module("source_build").notice(repo),
            "needs": [], "preflight": [], "warnings": ["fake mode: nothing is cloned or built"], "ready": True,
            "already": False, "fake": True}


# ---------------------------------------------------------------- the API

class Api:
    """The routes of one app session: the configuration (cfg, changed in place by Settings), the event stream,
    the host bridge and the task registry."""

    def __init__(self, cfg, emitter=None, bridge=None, registry=None):
        self.cfg = cfg
        self.emitter = emitter if emitter is not None else events.Emitter()
        self.bridge = bridge if bridge is not None else hostbridge.NullBridge()
        self.registry = registry if registry is not None else tasks.registry()
        self.registry.configure(self.emitter)
        self.lock = threading.RLock()
        self._cache = {}
        self._update = None
        self._started = False
        self.startup_cleanup = None
        self.on_internal = None              # f(method, path, error): the server logs the traceback
        self.out = None                      # where a job prints its lines (None: sys.stdout, if any)

    @property
    def fake(self):
        return bool(self.cfg.get("fake"))

    # ------------------------------------------------------------ dispatch

    def handle(self, method, path, query=None, body=None):
        """Answer one request: a Response (errors included; never raises)."""
        try:
            name, params, _pattern = match(method, path)
            if name in STREAM_ROUTES:
                raise ApiError("invalid", "%s is a stream: the server serves it" % path)
            handler = getattr(self, name)
            result = handler(params, query or {}, body)
            return result if isinstance(result, Response) else Response(result)
        except Exception as error:                  # every failure is an answer
            failure = translate(error)
            headers = {"Allow": ", ".join(failure.extra["allow"])} if "allow" in failure.extra else None
            cause = getattr(failure, "cause", None)     # of an answer whose sentence must not hold the error's text
            if failure.code == "internal" or cause is not None:
                self._log_error(method, path, cause or error)
            return Response(failure.body(), failure.status, headers=headers)

    def _log_error(self, method, path, error):
        """The error with its traceback for logs\\api.log, when a server listens. Never raises."""
        if self.on_internal is not None:
            try:
                self.on_internal(method, path, error)
            except Exception:
                pass

    @staticmethod
    def query_value(query, name, default=None):
        values = (query or {}).get(name)
        if isinstance(values, list):
            return values[0] if values else default
        return values if values is not None else default

    # ------------------------------------------------------------ shared checks

    def _job_running(self):
        jobs = _module("jobs")
        current = jobs.current()
        return current if current is not None and current.get("status") == "running" else None

    def busy(self):
        """{job, run, index, of} while a job runs here, {job, run, pid, what} while another process holds the data
        root, {play: runner, what: "play"} while a game that Play started runs, {what: "move"} while step 1 of the
        setup copies the data; else None."""
        current = self._job_running()
        if current is not None:
            return {"job": current["job"], "run": current.get("run"), "index": current.get("index"),
                    "of": current.get("of")}
        lock = _module("lock")
        work = self.cfg.get("work_dir") or paths.data_root()
        held = lock.busy(work)
        if held is not None and not held["info"].get("play"):
            info = held["info"]
            return {"job": info.get("job"), "run": info.get("run_id") or info.get("run"), "pid": info.get("pid"),
                    "what": held["what"]}
        state, info = lock.lock_state(lock.lock_path(work))
        if state == "live":
            info = info or {}
            if info.get("play") == "move":              # step 1 of the setup copies the data (firstrun._bring)
                return {"job": None, "run": None, "what": "move"}
            if info.get("play"):
                return {"job": None, "run": None, "play": info.get("runner"), "what": "play"}
            return {"job": None, "run": info.get("run_id"), "pid": info.get("pid"), "what": "run"}
        return None

    def _refuse_during_move(self, what):
        """What changes the runs or the library while they are copied (step 1 of the setup, "Move" in Settings) is
        refused: the copy, which is used from then on, would not have the change."""
        if self.registry.running(kinds=("move",)):
            raise ApiError("busy", DATA_COPIED % what)

    def _refuse_during_job(self, what):
        busy = self.busy()
        if busy is not None and busy.get("what") == "move":
            raise ApiError("busy", DATA_COPIED % what)
        if busy is not None and busy.get("what") == "play":
            raise ApiError("busy", "%s is not possible while %s" % (what, _module("lock").GAME_RUNS))
        if busy is not None:
            raise ApiError("busy", "%s is not possible while %s" % (
                what, "a benchmark runs (job %s)" % busy["job"] if busy.get("job")
                else _module("lock").RUN_IS_ON))

    def _refuse_during_tasks(self, what, besides=()):
        live = self.registry.running(kinds=[kind for kind in HEAVY_TASKS if kind not in besides])
        if live and live[0]["kind"] in ("play", "timed"):
            raise ApiError("busy", "%s is not possible while %s" % (
                what, _module("lock").GAME_RUNS if live[0]["kind"] == "play" else "a timed run is on"))
        if live:
            raise ApiError("busy", "%s waits until the %s task %s has finished or is cancelled" % (
                what, live[0]["kind"], live[0]["id"]))

    def _start(self, kind, fn, *args, runner=None, **kwargs):
        return {"task": self.registry.start_task(kind, fn, *args, runner=runner, **kwargs)}

    def _cached(self, key, ttl_s, compute):
        now = time.monotonic()
        with self.lock:
            hit = self._cache.get(key)
            if hit is not None and now - hit[0] < ttl_s:
                return hit[1]
        value = compute()
        with self.lock:
            self._cache[key] = (now, value)
        return value

    def forget(self, *keys):
        with self.lock:
            for key in keys or list(self._cache):
                self._cache.pop(key, None)

    def gpu(self):
        def compute():
            try:
                info = _module("winutil").gpu_info()
            except Exception as error:
                info = {"vendor": "other", "error": str(error)}
            vendor = info.get("vendor") if not info.get("error") else "unknown"
            return {"vendor": vendor, "name": info.get("name"), "driver": info.get("driver"),
                    "verified": vendor == "nvidia", "error": info.get("error")}
        return self._cached("gpu", GPU_TTL_S, compute)

    def capture_state(self, fresh=False):
        if fresh:
            self.forget("capture")
        return self._cached("capture", CAPTURE_TTL_S, lambda: _module("capture").status(self.cfg))

    def _runs_dir(self):
        return paths.runs_dir(self.cfg)

    def _run_dir(self, run_id):
        folder = _module("report").find_run(self._runs_dir(), run_id)
        if folder is None:
            raise ApiError("not_found", "no run %r" % run_id)
        return folder

    def _library_runner(self, runner_id):
        library = _module("library")
        if not library.RUNNER_ID.match(runner_id or ""):
            raise ApiError("not_found", "no runner %r in the library" % runner_id)
        return library.get_runner(self.cfg, runner_id)

    # ------------------------------------------------------------ app state, setup, readiness

    def state(self, params, query, body):
        capture = self.capture_state()
        problems = []
        for folder in paths.check_data_paths(self.cfg):
            problems += ["%s: %s" % (paths.FOLDER_WORDS.get(folder["folder"], folder["folder"]), text)
                         for text in folder["problems"]]
        gpu = self.gpu()
        return {"version": __version__, "setup_done": bool(self.cfg.get("setup_done")), "fake": self.fake,
                "busy": self.busy(), "update": self._update_summary(),
                "capture": {"backend": capture.get("backend"), "ready": bool(capture.get("ready")),
                            "detail": capture.get("detail"), "leftover_session": capture.get("leftover_session")},
                "gpu": {"vendor": gpu["vendor"], "name": gpu["name"], "verified": gpu["verified"]},
                "paths": {"ok": not problems, "problems": problems},
                "removed": {key: was.get("name") or key
                            for key, was in _module("library").removed_runners(self.cfg).items()},
                "tasks_running": len(self.registry.running())}

    def setup_steps(self, params, query, body):
        firstrun = _module("firstrun")
        return {"steps": firstrun.steps(self.cfg), "setup_done": bool(self.cfg.get("setup_done")),
                "fake": self.fake}

    def setup_act(self, params, query, body):
        firstrun = _module("firstrun")
        body = _need_dict(body)
        with self.lock:
            result = firstrun.act(self.cfg, params["step"], body, self.emitter, bridge=self.bridge,
                                  registry=self.registry)
        if params["step"] == "capture":
            self.forget("capture")
        return result

    def readiness(self, params, query, body):
        firstrun = _module("firstrun")
        cfg = self.cfg
        fake = self.fake
        items = []

        def add(identifier, title, state, detail):
            items.append({"id": identifier, "title": title, "state": state, "detail": detail})

        checked = firstrun.check_paths(cfg)
        add("data_folder", "Data folder", "ok" if checked["ok"] else "fail",
            "plain ASCII, no spaces, short enough for the flight plugin (%s)" % checked["source"] if checked["ok"]
            else checked["problem"] + (". Step 1 of the setup offers a folder that works" if checked["breaks_rule"]
                                       else ""))
        game = cfg.get("game_exe") or ""
        if not game:
            add("game", "Game file", "info" if fake else "todo",
                "not needed in fake mode" if fake else "pick %s in the setup" % firstrun.GAME_EXE_NAME)
        else:
            result = firstrun.check_game(game)
            add("game", "Game file", "ok" if result["ok"] else "fail",
                "image build stamp and size match" if result["ok"] else "; ".join(result["problems"]))
        gpu = self.gpu()
        if gpu["vendor"] == "nvidia":
            add("gpu", "Graphics card", "ok", "%s, driver %s (verified vendor; default preset a)" % (
                gpu["name"], gpu["driver"]))
        else:
            add("gpu", "Graphics card", "warn", "%s: graphics vendor not verified with rbench; default preset b%s" % (
                gpu["name"] or "not identified", " (%s)" % gpu["error"] if gpu.get("error") else ""))
        try:
            status = _module("runtimes").runtimes_status(cfg)
            needed = {name: item for name, item in status.items() if item["needed"]}
            missing = [item.get("label") or name for name, item in needed.items() if not item["installed"]]
            unverified = [item.get("label") or name for name, item in needed.items()
                          if item["installed"] and not item["verified"]]
            if fake:
                add("runtimes", "Runtimes", "info", "not needed in fake mode")
            elif missing:
                add("runtimes", "Runtimes", "todo", "to download: %s" % ", ".join(missing))
            elif unverified:
                add("runtimes", "Runtimes", "warn", "not verified: %s" % ", ".join(unverified))
            else:
                add("runtimes", "Runtimes", "ok", ", ".join("%s %s" % (item.get("label") or name, item["version"])
                                                              for name, item in needed.items()) + ", verified")
        except Exception as error:
            add("runtimes", "Runtimes", "fail", "cannot be checked: %s" % error)
        try:
            hook = _module("vendor").verify_hook_pack(cfg)
            if hook["ok"]:
                add("hook", "Flight hook", "ok", "hook pack %s verified" % hook.get("version"))
            else:
                add("hook", "Flight hook", "info" if fake else "fail", "; ".join(hook["problems"]) or "not verified")
        except Exception as error:
            add("hook", "Flight hook", "info" if fake else "fail", "cannot be checked: %s" % error)
        capture = self.capture_state()
        if capture.get("leftover_session"):
            add("capture", "Frame capture", "warn", "a capture session was left behind: clean it up in Settings")
        else:
            add("capture", "Frame capture", "ok" if capture.get("ready") else "todo", capture.get("detail"))
        for what, title in (("profile", "Title profile"), ("save", "Benchmark save")):
            record, problems = firstrun._active(cfg, what)
            if record is not None and not problems:
                detail = ("snapshot %s, motion blur %s, sharpening %s" % (record.get("version"),
                                                                         record.get("motion_blur"),
                                                                         record.get("sharpen"))
                          if what == "profile" else "\"%s\" (%s)" % (
                              record.get("title"), _module("save").kind_words(record.get("kind"))))
                add(what, title, "ok", detail)
            else:
                # The setup's own verdict on the step (one source of truth: optional in fake mode there too).
                state, detail = firstrun._step_snapshot(cfg, what)
                add(what, title, "info" if state == "optional" else "fail" if problems else "todo", detail)
        return {"items": items, "ready": sum(1 for item in items if item["state"] in ("ok", "info")),
                "of": len(items), "fake": fake}

    # ------------------------------------------------------------ runners

    def runners_list(self, params, query, body):
        library = _module("library")
        runners = _module("runners")
        found = []
        nvidia = self.gpu()["vendor"] == "nvidia"
        for entry in library.list_runners(self.cfg):
            item = dict(entry)
            item["kind"] = "library"
            if not nvidia:
                item["builds"] = [dict(build, nvprofile_hint=None) for build in item["builds"]]
            found.append(item)
        known = {item["id"] for item in found}
        colors = {item.get("color") for item in found}
        for name in runners.runner_ids(self.cfg):
            if name in known:
                continue
            try:
                definition = runners.resolve(self.cfg, name)
            except KeyError:
                continue
            color = library.next_color(colors)
            colors.add(color)
            found.append({"id": name, "display_name": definition.display_name, "name": definition.display_name,
                          "kind": definition.kind, "profile": definition.profile.name,
                          "color": color, "source": {"kind": definition.kind},
                          "builds": [{"key": definition.build_key, "label": runners.build_label(definition),
                                      "kind": definition.kind, "exe_sha256": None, "added_utc": None}],
                          "default_build": definition.build_key, "update": None,
                          "nvprofile": {}})
        return found

    def runners_running(self, params, query, body):
        """The programs with a window now, each with its full path where Windows tells it: what "Use a game that
        is running" offers, so that nobody has to find the runner's .exe by hand. Reads only."""
        timed = _module("timed")
        found = []
        for item in timed.targets(self.cfg):
            path = None
            if not self.fake:
                try:
                    path = _module("winutil").process_image(item["pid"])
                except Exception:
                    path = None
            # Only a program rbench can fly is a game to offer: a browser or a chat window is none.
            runner = False
            if path:
                try:
                    runner = bool(_module("inspect_exe").inspect(path).get("ok"))
                except Exception:
                    runner = False
            found.append({"pid": item["pid"], "exe": item["exe"], "front": item["front"], "path": path,
                          "runner": runner})
        return {"programs": found, "fake": self.fake}

    def runners_leftovers(self, params, query, body):
        """What builds from source left behind without adding anything (library.source_leftovers), with its size."""
        return {"leftovers": _module("library").source_leftovers(self.cfg)}

    def runners_caches(self, params, query, body):
        """How large each runner's shader cache is now (library.cache_sizes). null while a benchmark, a timed run or
        Play runs: what is measured does not share the drive with the count, and the game may be writing into its cache.
        A game that a launcher started uses no cache of rbench's."""
        plays = self.busy() is not None or self.registry.running(kinds=("timed", "play"))
        return {"caches": None if plays else _module("library").cache_sizes(self.cfg)}

    def runners_inspect(self, params, query, body):
        body = _need_dict(body)
        path = _text(body, "path")
        if not os.path.isabs(path):
            raise ApiError("invalid", "path must be the program's full path")
        shader = body.get("shader_dir")
        return _module("library").inspect_program(self.cfg, path, shader_dir=shader if isinstance(shader, str) and
                                                  shader else None)

    def runners_add(self, params, query, body):
        """Start adding a runner. runtime in the body, here and in runner_update: true when the user has read which
        further Direct3D 12 runtime rbench downloads for it (library.add_picked)."""
        library = _module("library")
        body = _need_dict(body)
        kind = body.get("kind")
        self._refuse_during_job("Adding a runner")
        if kind == "picked":
            path = _text(body, "path")
            name = body.get("display_name") if isinstance(body.get("display_name"), str) else None
            shader = body.get("shader_dir") if isinstance(body.get("shader_dir"), str) and body.get("shader_dir") \
                else None
            if not os.path.isabs(path) or not os.path.isfile(path):
                raise ApiError("invalid", "path must name the runner's program (.exe)")
            return self._start("unpack", library.add_picked, self.cfg, path, name=name, shader_dir=shader,
                               version=_optional_text(body, "version"), runtime=body.get("runtime") is True)
        if kind == "release":
            repo = _module("github").parse_repo(_text(body, "repo"))
            tag = body.get("tag") if isinstance(body.get("tag"), str) and body.get("tag") else None
            asset = body.get("asset") if isinstance(body.get("asset"), str) and body.get("asset") else None
            # exe: the runner program to take when the release's zip holds several (its path inside the zip).
            exe = body.get("exe") if isinstance(body.get("exe"), str) and body.get("exe") else None
            if self.fake:
                return self._start("download", tasks.simulated(
                    what="the release %s %s" % (repo, tag or "(newest)"),
                    result={"runner": None, "build": "rel-%s-0123abcd" % (tag or "v1.2.0"), "repo": repo}))
            named_by = _optional_text(body, "named_by")
            return self._start("download", library.add_release, self.cfg, repo, tag=tag, asset=asset, exe=exe,
                               hosts=_hosts(body), named_by=named_by and _module("github").parse_repo(named_by),
                               runtime=body.get("runtime") is True)
        if kind == "source":
            plan = body.get("plan")
            if not isinstance(plan, dict) or not plan.get("repo"):
                raise ApiError("invalid", "plan must be the answer of POST /api/github/source-plan")
            if self.fake or plan.get("fake"):
                return self._start("build", tasks.simulated(what="the source build of %s" % plan.get("repo"),
                                                            compiled=True, result={"build": plan.get("key"),
                                                                                   "runner": plan.get("runner")}))
            return self._start("build", library.add_source, self.cfg, plan, runtime=body.get("runtime") is True)
        raise ApiError("invalid", "kind must be picked, release or source")

    def runners_check_updates(self, params, query, body):
        """"Check for updates" on the Runners tab: a task that asks for every runner's update now. Not beside a run,
        which must not share the network or the disk with it (and no run starts beside it: HEAVY_TASKS), and not
        while the library is being moved, because the answers are written into it."""
        with self.lock:                                 # two presses at the same moment start one look
            if self.registry.running(kinds=("updates",)):
                raise ApiError("busy", "rbench is already looking for updates.")
            if self.registry.running(kinds=("move",)):
                raise ApiError("busy", "rbench does not look for updates while it moves a data folder. Try again when "
                               "that is done.")
            if self.busy() is not None or self.registry.running(kinds=("timed", "play")):
                raise ApiError("busy", "rbench does not look for updates while a benchmark, a timed run or Play runs. "
                               "Try again when it has ended.")
            if self.fake:
                return self._start("updates", tasks.simulated(what="the look for updates", total_bytes=0,
                                                              result={"message": FAKE_UPDATES}))
            return self._start("updates", _module("library").look_for_updates, self.cfg)

    def github_releases(self, params, query, body):
        github = _module("github")
        repo = github.parse_repo(self.query_value(query, "repo") or "")
        pre = _flag(self.query_value(query, "pre"))
        if self.fake:
            return fake_releases(repo, pre)
        return _module("library").list_releases(self.cfg, repo, include_pre=pre)

    def github_file_hosts(self, params, query, body):
        """The hosts that a download of a release's file would use (library.file_hosts), for a repository on another
        site than GitHub."""
        github = _module("github")
        repo = github.parse_repo(self.query_value(query, "repo") or "")
        tag, asset = (_text({key: self.query_value(query, key)}, key) for key in ("tag", "asset"))
        if self.fake:
            return {"hosts": [github.host_of(repo) or "github.com", "files.example.net"], "fake": True}
        return _module("library").file_hosts(self.cfg, repo, tag, asset)

    def github_projects(self, params, query, body):
        """One page of the projects of a site that runs Forgejo or Gitea, for the page's "Find on a site"."""
        github, forge = _module("github"), _module("forge")
        host = github.parse_site(self.query_value(query, "site"))
        words, word = (self.query_value(query, key) or "" for key in ("words", "word"))
        sort, page = self.query_value(query, "sort", "updated"), self.query_value(query, "page", "1")
        if sort not in forge.SORTS:
            raise ApiError("invalid", "sort must be one of: %s" % ", ".join(forge.SORTS))
        if not re.fullmatch("[1-9][0-9]{0,5}", page):
            raise ApiError("invalid", "page must be a whole number from 1")
        if self._measuring():
            raise ApiError("busy", "rbench does not search a site while a benchmark or a timed run is on. Try again "
                           "when it has ended.")
        return (fake_projects if self.fake else github.projects)(host, words, sort, int(page), word)

    def github_source_plan(self, params, query, body):
        body = _need_dict(body)
        repo = _module("github").parse_repo(_text(body, "repo"))
        ref = body.get("ref") if isinstance(body.get("ref"), str) and body.get("ref") else None
        if self.fake:
            return fake_source_plan(repo, ref)
        return _module("library").plan_source(self.cfg, repo, ref)

    def _measuring(self):
        """Whether a benchmark or a recording (a timed run) runs. Play is neither."""
        live = self.busy()
        return (live is not None and live.get("what") not in ("play", "move")) or bool(
            self.registry.running(kinds=("timed",)))

    def lab_builds(self, params, query, body):
        """The builds the PortWatch Lab is testing (lablist.py), read from its site when the screen asks; never
        while a benchmark or a recording runs."""
        lablist = _module("lablist")
        vendor = self.gpu()["vendor"]
        if self.fake:
            return lablist.fake_builds(vendor)
        return lablist.builds(vendor, refresh=_flag(self.query_value(query, "refresh")), ask=not self._measuring())

    def runner_update(self, params, query, body):
        library = _module("library")
        body = _need_dict(body)
        runner_id = params["id"]
        record = self._library_runner(runner_id)
        kind = body.get("kind") or "release"
        runtime = body.get("runtime") is True
        self._refuse_during_job("Updating a runner")
        source = record.get("source") or {}
        repo = source.get("repo")
        if kind == "picked":
            original = source.get("original_path")
            if not original or not os.path.isfile(original):
                raise ApiError("not_found", "the program this runner was picked from is no longer there")
            return self._start("unpack", library.add_picked, self.cfg, original, runner_id=runner_id,
                               version=_optional_text(body, "version"), runtime=runtime, runner=runner_id)
        if kind not in ("release", "rebuild"):
            raise ApiError("invalid", "kind must be release, rebuild or picked")
        if not repo:
            raise ApiError("refused", "this runner has no repository (it was picked from a folder): add the "
                           "changed program as a new build")
        if self.fake:
            return self._start("download" if kind == "release" else "build", tasks.simulated(
                what="the %s of %s" % ("newest release" if kind == "release" else "rebuild", repo),
                compiled=kind == "rebuild", result={"runner": runner_id}), runner=runner_id)
        if kind == "release":
            tag = body.get("tag") if isinstance(body.get("tag"), str) and body.get("tag") else None
            return self._start("download", library.add_release, self.cfg, repo, tag=tag, runner_id=runner_id,
                               hosts=_hosts(body), runtime=runtime, runner=runner_id)
        ref = body.get("ref") if isinstance(body.get("ref"), str) and body.get("ref") else None
        if ref is None:
            built = [build for build in library.list_builds(self.cfg, runner_id)
                     if (build.get("source") or {}).get("kind") == "source"]
            ref = (built[0].get("source") or {}).get("ref") if built else None
            # What the badge offers is what is built: a newer tag, or a ref that has moved ("main@0123abc").
            found = record.get("update") or {}
            if found.get("available") and found.get("kind") == "rebuild":
                offer = next((item for item in found.get("results") or [] if item.get("kind") == "rebuild"), {})
                ref = library.offered_ref(dict(offer, available=found["available"]))
        cfg = self.cfg

        def rebuild(progress=None, cancel=None):
            plan = library.plan_source(cfg, repo, ref)
            return library.add_source(cfg, plan, progress=progress, cancel=cancel, runtime=runtime)

        return self._start("build", rebuild, runner=runner_id)

    def _runner_entry(self, runner_id):
        for entry in _module("library").list_runners(self.cfg):
            if entry["id"] == runner_id:
                return dict(entry, kind="library")
        raise ApiError("not_found", "no runner %r in the library" % runner_id)

    def _runners_changed(self, runner_id):
        """Tell every open window of a new name, another default build or launcher, what became of an NVIDIA profile, an
        emptied cache or a removal. What a task adds they hear of at the task's end."""
        self.emitter("runners_changed", runner=runner_id)

    def runner_put(self, params, query, body):
        body = _need_dict(body)
        self._library_runner(params["id"])
        name = body.get("display_name")
        default = body.get("default_build")
        if name is not None and not isinstance(name, str):
            raise ApiError("invalid", "display_name must be text")
        if default is not None and not isinstance(default, str):
            raise ApiError("invalid", "default_build must be a build key")
        self._refuse_during_move("Changing a runner")
        _module("library").rename_runner(self.cfg, params["id"], display_name=name, default_build=default)
        self._runners_changed(params["id"])
        return self._runner_entry(params["id"])

    def runner_remove_build(self, params, query, body):
        self._library_runner(params["id"])
        self._refuse_during_move("Removing a build")
        _module("library").remove_build(self.cfg, params["id"], params["key"])
        self._runners_changed(params["id"])
        return {}

    def runner_remove(self, params, query, body):
        self._library_runner(params["id"])
        self._refuse_during_move("Removing a runner")
        left = _module("library").remove_runner(self.cfg, params["id"])
        self._runners_changed(params["id"])
        return left

    def runner_remove_leftover(self, params, query, body):
        self._refuse_during_move("Removing what a source build left")
        try:
            _module("library").remove_leftover(self.cfg, params["id"])
        finally:                    # also when it failed: a page that was opened meanwhile did not get it in its list
            self._runners_changed(params["id"])
        return {}

    def runner_open_folder(self, params, query, body):
        self._library_runner(params["id"])
        self.bridge.open_path(_module("library").runner_dir(self.cfg, params["id"]))
        return {}

    def runner_clear_cache(self, params, query, body):
        self._library_runner(params["id"])
        result = _module("library").clear_cache(self.cfg, params["id"])
        self._runners_changed(params["id"])
        return {"bytes_freed": result.get("bytes_freed", 0)}

    def runner_nvprofile(self, params, query, body):
        library = _module("library")
        self._library_runner(params["id"])
        library.get_build(self.cfg, params["id"], params["key"])
        self._refuse_during_job("Setting the NVIDIA profile")
        if self.fake:
            state, text = library.nvprofile_text(3)
            return {"code": 3, "state": state, "text": text, "simulated": True}
        result = library.apply_nvprofile(self.cfg, params["id"], params["key"], owner_hwnd=self._owner())
        self._runners_changed(params["id"])
        return result

    def runner_play(self, params, query, body):
        firstrun = _module("firstrun")
        body = _need_dict(body)
        purpose = body.get("purpose") or "profile"
        if purpose not in ("profile", "save"):
            raise ApiError("invalid", "purpose must be profile or save")
        data_dir = body.get("data_dir")
        if data_dir is not None and (not isinstance(data_dir, str) or not os.path.isabs(data_dir)):
            raise ApiError("invalid", "data_dir must be a full path or null")
        # start: "new" (default), "benchmark" (a copy of the benchmark save) or {"folder": a folder with a save}.
        start = body.get("start")
        if start not in (None, "new", "benchmark") and not (
                isinstance(start, dict) and isinstance(start.get("folder"), str) and os.path.isabs(start["folder"])):
            raise ApiError("invalid", "start must be new, benchmark or {folder: a full path}")
        if start not in (None, "new") and data_dir is not None:
            raise ApiError("invalid", "start does not go with data_dir")
        runner, build = firstrun._play_runner(self.cfg, {"runner": params["id"], "build": body.get("build")})
        return firstrun.start_play(self.cfg, runner, build, purpose, self.emitter, self.registry, data_dir=data_dir,
                                   start=None if start == "new" else start)

    def _saves_runner(self, runner, build=None, play=False):
        """(runner id, build key) of a question about saves. Those of a runner that was removed are still there: only to
        play them takes one of the library."""
        if not play and runner in _module("library").removed_runners(self.cfg):
            return runner, None
        return _module("firstrun")._play_runner(self.cfg, {"runner": runner, "build": build})

    def runner_playthrough(self, params, query, body):
        """look=1: also look for saves on this PC to start from (the Play menu); it can take a moment."""
        return _module("playthrough").status(self.cfg, self._saves_runner(params["id"])[0],
                                             _flag(self.query_value(query, "look")))

    def runner_playthrough_act(self, params, query, body):
        """save: main (the one all runners share) or own (this runner's). action: play (start: null goes on with it,
        {backup: id} goes back first, and else what the save is made from: new, {main: true}, {runner: id}, {earlier:
        id} or {folder: a full path}), restore (backup: its id) or open. main: the id of the main save that the user
        saw, null for none; refused when it is another one by now."""
        firstrun, playthrough = _module("firstrun"), _module("playthrough")
        body = _need_dict(body)
        action, which = body.get("action"), body.get("save")
        runner, build = self._saves_runner(params["id"], body.get("build"), action == "play")
        if which not in ("main", "own"):
            raise ApiError("invalid", "save must be main or own")
        who = playthrough.MAIN if which == "main" else runner
        if "main" in body and body["main"] != playthrough.main_id(self.cfg):
            raise ApiError("refused", "Your main save is another one by now, so nothing was done. Close this and open "
                                      "it again.")
        try:
            if action == "play":
                start = body.get("start")
                if start not in (None, "new") and not (isinstance(start, dict) and len(start) == 1 and (
                        start.get("main") is True
                        or any(isinstance(start.get(key), str) for key in ("runner", "earlier", "backup"))
                        or isinstance(start.get("folder"), str) and os.path.isabs(start["folder"]))):
                    raise ApiError("invalid", "start must be new, {main: true}, {runner: id}, {earlier: id}, {backup: "
                                              "id} or {folder: a full path}")
                return firstrun.start_main_play(self.cfg, runner, build, self.emitter, self.registry, which, start)
            if action == "restore":
                firstrun._refuse_if_busy(self.cfg, self.registry, "Restoring a save")
                playthrough.restore(self.cfg, who, body.get("backup"))
                return playthrough.status(self.cfg, runner, look=False)
            if action == "open":
                if not playthrough.exists(self.cfg, who):
                    raise ApiError("not_found", "there is no such save yet")
                self.bridge.open_path(playthrough.folder_of(self.cfg, who))
                return {}
        except playthrough.PlaythroughError as error:
            raise ApiError(error.code, str(error))
        raise ApiError("invalid", "action must be play, restore or open")

    def runner_launcher(self, params, query, body):
        """The runner's own launcher (launchers.py). action: open (it starts, or "ask" says what there is to choose
        from), look ("ask" always), take ("program" and "take" of an offer, and its hosts: a task, which starts it at
        its end), choose (the engine opens Windows' dialog, then it starts; an error with "chosen" is one of the start:
        the runner has that launcher now), info, folder or remove. take, choose and remove need "copy" and "older": what
        the user was told that goes to the Recycle Bin. The page is told no folder of the PC and sends none."""
        launchers, body, runner = _module("launchers"), _need_dict(body), params["id"]
        action, told = body.get("action"), _told(body)
        self._library_runner(runner)
        with launchers.plain_errors():
            if action in ("open", "look", "choose"):
                self._refuse_launcher(action)
            if action == "open":
                return self._open_launcher(runner)
            if action == "look":
                return {"opened": None, "ask": launchers.look(self.cfg, runner)}
            if action == "take":
                return self._take_launcher(runner, body)
            if action == "choose":
                title, filters = hostbridge.FILE_PURPOSES["launcher_exe"]
                path = self.bridge.pick_file(title, filters, launchers.start_folder(self.cfg, runner))
                if not path:
                    return {"opened": None}
                self._refuse_launcher(action)           # a benchmark may have begun while the dialog was open
                self._library_runner(runner)
                launchers.choose(self.cfg, runner, path, told)
                self._runners_changed(runner)
                try:
                    return self._start_new_launcher(runner, os.path.basename(path), "chosen", self._owner())
                except launchers.LauncherError as error:
                    raise ApiError(error.code, str(error), chosen=True) from None
            if action == "info":
                return launchers.info(self.cfg, runner)
            if action == "folder":
                self.bridge.open_path(launchers.program_folder(self.cfg, runner))
                return {}
            if action == "remove":
                self._refuse_during_move("Removing a launcher")
                _module("library").refuse_while_running(self.cfg, "Removing a launcher")
                launchers.refuse_while_open(self.cfg, runner)
                left = launchers.remove(self.cfg, runner, told=told)
                self._runners_changed(runner)
                return {"left": left}
        raise ApiError("invalid", "action must be open, look, take, choose, info, folder or remove")

    def _refuse_launcher(self, action):
        what = "Opening a launcher"
        self._refuse_during_job(what)
        self._refuse_during_move(what)
        self._refuse_during_tasks(what, besides=[kind for kind in HEAVY_TASKS if kind not in ("play", "timed")])
        if action in ("take", "choose") and self.registry.running(kinds=("launcher",)):
            raise ApiError("busy", "rbench is making a launcher ready already.")

    def _open_launcher(self, runner):
        launchers = _module("launchers")
        return launchers.start(self.cfg, runner, self._owner()) or {
            "opened": None, "ask": launchers.look(self.cfg, runner, opening=True)}

    def _start_new_launcher(self, runner, name, what, owner):
        """Start the one that was just chosen or made ready (what). It may be gone already."""
        launchers = _module("launchers")
        started = launchers.start(self.cfg, runner, owner)
        if not started:
            raise launchers.LauncherError(launchers.GONE % (name, what))
        return started

    def _take_launcher(self, runner, body):
        launchers, program = _module("launchers"), _text(body, "program")
        source = {key: _text(body, key) for key in ("build", "tag") if body.get(key) is not None}
        if len(source) != 1:
            raise ApiError("invalid", "build or tag must be given")
        hosts, told, owner = _hosts(body), _told(body), self._owner()

        def take(progress=None, cancel=None):
            """The result has no more than these: other keys are those of an update, which the page would act upon."""
            with launchers.plain_errors():
                name = launchers.take(self.cfg, runner, program, source, hosts, told, progress, cancel)
                self._runners_changed(runner)
                _module("fetch").check_cancel(cancel)           # it is ready, and it does not start any more
                busy = _module("firstrun").busy_reason(self.cfg, self.registry)
                if busy:
                    return {"opened": None, "message": "The launcher is ready, but it was not started: %s. Press Open "
                                                       "launcher later." % busy}
                progress(line="starting %s" % name)
                if self.fake:
                    return {"opened": name, "message": FAKE_LAUNCHER % name}
                self._start_new_launcher(runner, name, "ready", owner)
                return {"opened": name, "message": "Started %s." % name}

        with self.lock:                                 # two presses at the same moment start one
            self._refuse_launcher("take")
            return self._start("launcher", take, runner=runner)

    def _owner(self):
        try:
            return int(self.bridge.window_handle() or 0)
        except Exception:
            return 0

    # ------------------------------------------------------------ tasks, jobs

    def tasks_list(self, params, query, body):
        return self.registry.list_tasks()

    def task_cancel(self, params, query, body):
        found = self.registry.get(params["id"])
        if found is None:
            raise ApiError("not_found", "no task %r" % params["id"])
        return {"cancelled": self.registry.cancel_task(params["id"]), "status": found["status"]}

    def own_settings(self, params, query, body):
        """The runners with graphics settings of the user's own that a job can use (settings_from)."""
        return {"runners": _module("mysettings").available(self.cfg)}

    def jobs_plan(self, params, query, body):
        return _module("jobs").plan(self.cfg, _need_dict(body, "a job request"))

    def jobs_start(self, params, query, body):
        jobs = _module("jobs")
        request = _need_dict(body, "a job request")
        current = self._job_running()
        if current is not None:
            raise ApiError("busy", "job %s is running: one job at a time" % current["job"], job=current["job"])
        self._refuse_during_tasks("A benchmark")
        return {"job": jobs.start(self.cfg, request, self.emitter, owner_hwnd=self._owner(), out=self.out)}

    def jobs_current(self, params, query, body):
        return _module("jobs").current()

    def jobs_stop(self, params, query, body):
        body = _need_dict(body)
        return _module("jobs").request_stop(self.cfg, force=_flag(body.get("force")), by="user")

    # ------------------------------------------------------------ timed runs (timed.py)

    def timed_targets(self, params, query, body):
        """What the timed-run card offers: the programs with a window now, the scene suggestions, the limits."""
        timed, lab = _module("timed"), _module("lab")
        return {"targets": timed.targets(self.cfg), "scenes": list(timed.SCENES),
                "seconds": {"default": timed.DEFAULT_SECONDS, "min": timed.SECONDS_RANGE[0],
                            "max": timed.SECONDS_RANGE[1]},
                "countdown": {"default": timed.DEFAULT_COUNTDOWN_S, "min": timed.COUNTDOWN_RANGE[0],
                              "max": timed.COUNTDOWN_RANGE[1]},
                "scene_max_chars": timed.SCENE_MAX_CHARS, "fake": self.fake,
                "standards": [{"name": lab.NAME, "title": lab.TITLE, "rule": lab.STANDARD,
                               "upscalers": [[key, lab.UPSCALERS[key]] for key in lab.UPSCALERS],
                               "min_seconds": lab.MIN_RUN_SECONDS, "default_seconds": lab.DEFAULT_RUN_SECONDS}]}

    def timed_start(self, params, query, body):
        """Record a running game for a fixed time (a task of kind "timed"; cancel it to stop the recording)."""
        timed = _module("timed")
        body = _need_dict(body, "a timed-run request")
        asked = {"process": body.get("process"), "pid": body.get("pid"), "scene": body.get("scene"),
                 "label": body.get("label"), "seconds": body.get("seconds"), "countdown": body.get("countdown"),
                 "standard": body.get("standard"), "upscaler": body.get("upscaler")}
        current = self._job_running()
        if current is not None:
            raise ApiError("busy", "job %s is running: a timed run waits until it has finished" % current["job"])
        # A game that rbench's own Play started may be recorded like any other running game; timed.prepare refuses
        # another program while a play runs.
        if (self.busy() or {}).get("what") != "play":
            self._refuse_during_job("A timed run")
        self._refuse_during_tasks("A timed run", besides=("play",))
        ready = timed.prepare(self.cfg, **asked)
        owner = self._owner()

        def record(progress=None, cancel=None):
            result = timed.run(self.cfg, pid=ready["target"]["pid"], process=ready["target"]["exe"],
                               scene=ready["scene"], label=ready["label"], seconds=ready["seconds"],
                               countdown=ready["countdown"], emit=self.emitter, cancel=cancel,
                               standard=(ready["standard"] or {}).get("name"),
                               upscaler=(ready["standard"] or {}).get("upscaler"),
                               out=tasks.LineWriter(progress), owner_hwnd=owner)
            answer = {"run": result["run"], "status": result["status"], "verdict": result["verdict"],
                      "fps": result["fps"]}
            if result.get("failure"):
                answer["message"] = "%s: %s" % (result["failure"]["code"], result["failure"]["detail"])
            if result["status"] == "aborted":
                answer["cancelled"] = True
            return answer

        started = self._start("timed", record, runner=ready["runner"])
        started.update(runner=ready["runner"], process=ready["target"]["exe"], scene=ready["scene"],
                       seconds=ready["seconds"], countdown=ready["countdown"],
                       standard=(ready["standard"] or {}).get("name"))
        return started

    def events(self, params, query, body):           # served by server.py (a stream)
        raise ApiError("invalid", "the event stream is served by the server")

    # ------------------------------------------------------------ runs and comparisons

    def runs_list(self, params, query, body):
        limit = self.query_value(query, "limit")
        if limit not in (None, ""):
            try:
                limit = max(0, int(limit))
            except ValueError:
                raise ApiError("invalid", "limit must be a whole number")
        else:
            limit = None
        value = lambda name: self.query_value(query, name) or None            # noqa: E731
        return _module("report").list_runs(self._runs_dir(), runner=value("runner"), preset=value("preset"),
                                           verdict=value("verdict"), q=value("q"), limit=limit)

    def run_detail(self, params, query, body):
        return _module("report").run_detail(self._run_dir(params["id"]))

    def run_checks(self, params, query, body):
        folder = self._run_dir(params["id"])
        path = os.path.join(folder, "checks.json")
        try:
            with open(path, "r", encoding="utf-8-sig") as handle:
                return json.load(handle)
        except FileNotFoundError:
            raise ApiError("not_found", "the run %s has no checks yet" % params["id"])
        except (OSError, ValueError) as error:
            raise ApiError("internal", "the checks of %s cannot be read: %s" % (params["id"], error))

    def run_frames(self, params, query, body):
        zone = self.query_value(query, "zone")
        if zone in (None, ""):
            raise ApiError("invalid", "zone is required (?zone=1)")
        buckets = self.query_value(query, "buckets") or 1200
        return _module("series").frame_buckets(self._run_dir(params["id"]), zone, buckets)

    def run_histogram(self, params, query, body):
        zone = self.query_value(query, "zone") or None
        bin_ms = self.query_value(query, "bin_ms") or 1
        max_ms = self.query_value(query, "max_ms") or 80
        return _module("series").histogram(self._run_dir(params["id"]), zone, bin_ms, max_ms)

    def run_report(self, params, query, body):
        folder = self._run_dir(params["id"])
        path = os.path.join(folder, "report.md")
        try:
            with open(path, "r", encoding="utf-8-sig") as handle:
                text = handle.read()
        except FileNotFoundError:
            raise ApiError("not_found", "the run %s has no report yet" % params["id"])
        return Response(text, content_type="text/markdown; charset=utf-8")

    def run_screenshot(self, params, query, body):
        path = _module("shots").path_of(self._run_dir(params["id"]), params["name"])
        try:
            with open(path or "", "rb") as handle:
                return Response(handle.read(), content_type="image/jpeg")
        except OSError:
            raise ApiError("not_found", "the run %s has no screenshot %s" % (params["id"], params["name"]))

    def run_label(self, params, query, body):
        body = _need_dict(body)
        if "label" not in body:
            raise ApiError("invalid", "label is required")
        self._refuse_during_move("Labelling a run")
        return _module("report").set_label(self._run_dir(params["id"]), body["label"])

    def run_open_folder(self, params, query, body):
        self.bridge.open_path(self._run_dir(params["id"]))
        return {}

    def _export_dest(self, body):
        dest = body.get("dest")
        if dest is not None:
            if not isinstance(dest, str) or not os.path.isabs(dest):
                raise ApiError("invalid", "dest must be a full path")
            return dest
        return self.bridge.pick_folder(hostbridge.FOLDER_PURPOSES["export"])

    def run_export(self, params, query, body):
        body = _need_dict(body)
        folder = self._run_dir(params["id"])
        fmt = body.get("fmt") or "md"
        if fmt not in _module("export").FORMATS + ("lab",):
            raise ApiError("invalid", "fmt must be md, csv, json or lab")
        if fmt == "lab":
            # The frame-time log for the PortWatch Lab's form (lab.py): refused before any dialog when the run
            # has no measured frames.
            run = _module("report").load_run(folder)["run"]
            _module("lab").lab_log_text(folder, run if isinstance(run, dict) else {})
        dest = self._export_dest(body)
        if not dest:
            return {"path": None}
        if fmt == "lab":
            return {"path": _module("export").export_lab_log(folder, dest)}
        return {"path": _module("export").export_run(folder, dest, fmt)}

    def _compare_dirs(self, body):
        ids = body.get("runs")
        if ids in (None, []):
            return self.latest_repeats()
        if not isinstance(ids, list) or not all(isinstance(item, str) for item in ids):
            raise ApiError("invalid", "runs must be a list of run ids")
        return [(run_id, self._run_dir(run_id)) for run_id in dict.fromkeys(ids)]

    def latest_repeats(self):
        """[(run id, folder)] compared when no run is chosen (Home and the Compare page): report.latest_repeats."""
        report = _module("report")
        chosen = [(run_id, report.find_run(self._runs_dir(), run_id))
                  for run_id in report.latest_repeats(report.list_runs(self._runs_dir()))]
        return [item for item in chosen if item[1]]

    def compare(self, params, query, body):
        body = _need_dict(body)
        picked = self._compare_dirs(body)
        data = _module("report").compare_page([folder for _id, folder in picked],
                                              include_invalid=_flag(body.get("include_invalid")))
        if isinstance(data, dict):
            data = dict(data, picked=[run_id for run_id, _folder in picked])
        return data

    def compare_export(self, params, query, body):
        body = _need_dict(body)
        fmt = body.get("fmt") or "md"
        export = _module("export")
        if fmt not in export.FORMATS:
            raise ApiError("invalid", "fmt must be md, csv or json")
        picked = self._compare_dirs(body)
        if not picked:
            raise ApiError("invalid", "there is no run to compare")
        dest = self._export_dest(body)
        if not dest:
            return {"path": None}
        return {"path": export.export_compare([folder for _id, folder in picked], dest, fmt,
                                              include_invalid=_flag(body.get("include_invalid")))}

    # ------------------------------------------------------------ the Advanced page

    def _advanced_index(self):
        return _module("advindex").of(self._runs_dir(), paths.advanced_cache_dir(self.cfg))

    def _advanced_quiet(self):
        """Whether a frame file or a large log may be read for the first time now: not beside a benchmark of this
        or another rbench program, a timed run or Play once."""
        return self.busy() is None and not self.registry.running(kinds=("timed", "play"))

    def _advanced_budget(self):
        """The seconds one request may spend on making entries of the index: a tenth of them beside a benchmark."""
        return 0.5 if self._advanced_quiet() else 0.05

    def _advanced_frames(self, run_id):
        """(run folder, Frames): from the cache, else by a first reading when that is allowed now (else Busy). A
        new cache's figures are handed to the index. The index is never brought up to date here: only a table
        request makes entries."""
        advcache = _module("advcache")
        folder = self._run_dir(run_id)
        cache = paths.advanced_cache_dir(self.cfg)
        found = advcache.load(cache, folder)
        if found is None:
            found = advcache.get(cache, folder, may_read=self._advanced_quiet())
            self._advanced_index().note_frames(run_id, found.header)
        return folder, found

    def _advanced_scope(self, query):
        """("pass", n), ("lap", "warm" | "measured") or ("run",) from exactly one of ?pass=, ?lap=, ?whole=1."""
        value = lambda name: self.query_value(query, name)            # noqa: E731
        given = [name for name in ("pass", "lap", "whole") if value(name) not in (None, "")]
        if len(given) != 1:
            raise ApiError("invalid", "one of pass, lap or whole is required (?pass=3, ?lap=measured or ?whole=1)")
        if given[0] == "pass":
            try:
                return ("pass", int(value("pass")))
            except (TypeError, ValueError):
                raise ApiError("invalid", "pass must be a whole number")
        if given[0] == "lap":
            if value("lap") not in ("warm", "measured"):
                raise ApiError("invalid", "lap must be warm or measured")
            return ("lap", value("lap"))
        return ("run",)

    def _advanced_number(self, query, name, required=False):
        """A query value as a finite number, or None when it is not given."""
        value = self.query_value(query, name)
        if value in (None, ""):
            if required:
                raise ApiError("invalid", "%s is required" % name)
            return None
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise ApiError("invalid", "%s must be a number" % name)
        if number != number or number in (float("inf"), float("-inf")):
            raise ApiError("invalid", "%s must be a number" % name)
        return number

    def advanced_columns(self, params, query, body):
        advindex, advchart = _module("advindex"), _module("advchart")
        return {"schema": "rbench-advanced-columns-1", "columns": list(advindex.COLUMNS),
                "groups": [list(group) for group in advindex.GROUPS],
                "ops": {kind: list(words) for kind, words in advindex.OPS.items()},
                "defaults": {rows: list(ids) for rows, ids in advindex.DEFAULT_COLUMNS.items()},
                "limits": {"rows": advindex.MAX_LIMIT, "default_rows": advindex.DEFAULT_LIMIT,
                           "filters": advindex.MAX_FILTERS, "sort": advindex.MAX_SORT,
                           "candles": advchart.MAX_CANDLES, "frames": advchart.MAX_FRAMES,
                           "overlay": advchart.MAX_OVERLAY, "steps_s": list(advchart.LADDER_S)},
                "explain": dict(advindex.EXPLAIN), "frames_states": dict(advindex.FRAMES_STATES)}

    def advanced_table(self, params, query, body):
        """The table's rows. This is the one route that makes entries of the index, and never without a budget;
        beside a benchmark only a request for all runs makes any, and none reads a large log of the game."""
        request = dict(_need_dict(body, "a table query"))
        fresh = _flag(request.pop("fresh", False))
        index = self._advanced_index()
        quiet = self._advanced_quiet()
        index.refresh(force=fresh, budget_s=self._advanced_budget(), make=quiet or request.get("runs") is None,
                      read_logs=quiet)
        return _module("advindex").query(index, request)

    def advanced_read(self, params, query, body):
        """Start the task that reads the frame files of runs whose frames were not read yet: those named, else
        every such run the index knows. Not in HEAVY_TASKS: a job may start beside it, and the task then stops by
        itself within one run."""
        advcache, advindex = _module("advcache"), _module("advindex")
        body = _need_dict(body)
        self._refuse_during_job("Reading frames")
        if self.registry.running(kinds=("frames",)):
            raise ApiError("busy", "rbench is already reading frames")
        wanted = body.get("runs")
        if wanted is not None and (not isinstance(wanted, list) or not all(isinstance(item, str) for item in wanted)):
            raise ApiError("invalid", "runs must be a list of run ids")
        index = self._advanced_index()
        index.refresh(budget_s=0.5)
        cache = paths.advanced_cache_dir(self.cfg)
        find_run = _module("report").find_run
        names, size = [], 0
        for name in dict.fromkeys(wanted) if wanted is not None else list(index.order):
            folder = find_run(self._runs_dir(), name)
            if folder is None or name not in index.entries or advindex.frames_state(index.entries[name]) != "not_read":
                continue
            names.append(name)
            try:
                size += os.path.getsize(os.path.join(folder, "presentmon-frames.csv"))
            except OSError:
                pass
        if not names:
            return {"task": None, "runs": 0, "bytes": 0}

        def read(progress=None, cancel=None):
            done = 0
            for name in names:
                if cancel is not None and cancel.is_set():
                    return {"cancelled": True, "read": done, "of": len(names)}
                if not self._advanced_quiet():
                    return {"read": done, "of": len(names), "message":
                            "Stopped: a benchmark or a game started. %d of %d runs were read." % (done, len(names))}
                folder = find_run(self._runs_dir(), name)
                problem = None if folder else "This run's folder is no longer there."
                if folder:
                    try:
                        index.note_frames(name, advcache.get(cache, folder).header)
                        done += 1
                    except OSError as error:            # its own text would name the file with the user's folders
                        problem = error.strerror or type(error).__name__
                    except Exception as error:          # one run that cannot be read does not end the task
                        if type(error) in ODD_DATA_ERRORS:      # as the routes of one run say it; the text to the log
                            problem = ODD_RUN % ("this run", NO_FRAMES_READ)
                            self._log_error("POST", "/api/advanced/read (run %s)" % name, error)
                        else:
                            problem = str(error) or type(error).__name__
                if problem:
                    progress(line="%s: %s" % (name, problem))
                progress(line="%d of %d runs read" % (done, len(names)))
            if done < len(names):       # the box keeps its last lines only: the end says that some were left
                left = len(names) - done
                return {"read": done, "of": len(names), "message":
                        "%d of %d runs were read. %d could not be read: select %s in the table to see why."
                        % (done, len(names), left, "it" if left == 1 else "one of them")}
            return {"read": done, "of": len(names)}
        return dict(self._start("frames", read), runs=len(names), bytes=size)

    def advanced_run(self, params, query, body):
        """One run for the chart, without reading a frame file and without waiting for the index."""
        advcache, advindex = _module("advcache"), _module("advindex")
        folder = self._run_dir(params["id"])
        index = self._advanced_index()
        index.refresh(make=False)
        with _own_files("the run cannot be shown here"):
            frames = advcache.load(paths.advanced_cache_dir(self.cfg), folder)
            return advindex.run_view(index, params["id"], folder, frames.header if frames else None,
                                     read_log=self._advanced_quiet())

    def advanced_candles(self, params, query, body):
        advchart = _module("advchart")
        scope = self._advanced_scope(query)
        step, want = self._advanced_number(query, "step"), self._advanced_number(query, "want")
        from_s, to_s = self._advanced_number(query, "from"), self._advanced_number(query, "to")
        with _own_files(NO_FRAMES_SHOWN):
            folder, found = self._advanced_frames(params["id"])
            started = _capture_started(folder) if scope == ("run",) else None
            return advchart.candles(found, scope, step, from_s, to_s,
                                    int(want) if want else advchart.DEFAULT_CANDLES, capture_started=started)

    def advanced_frames(self, params, query, body):
        advchart = _module("advchart")
        scope = self._advanced_scope(query)
        from_s, to_s = self._advanced_number(query, "from", True), self._advanced_number(query, "to", True)
        with _own_files(NO_FRAMES_SHOWN):
            folder, found = self._advanced_frames(params["id"])
            started = _capture_started(folder) if scope == ("run",) else None
            return advchart.frame_line(found, scope, from_s, to_s, capture_started=started)

    def advanced_marks(self, params, query, body):
        """The marks and the lower charts' series. A large log of the game is not read beside a benchmark."""
        scope = self._advanced_scope(query)
        from_s, to_s = self._advanced_number(query, "from"), self._advanced_number(query, "to")
        with _own_files("the marks of its chart cannot be shown"):
            folder, found = self._advanced_frames(params["id"])
            return _module("advmarks").marks(folder, _run_json(folder), found, scope, from_s, to_s,
                                             jobs_dir=paths.jobs_dir(self.cfg), may_read=self._advanced_quiet())

    def advanced_overlay(self, params, query, body):
        """Up to four runs on one zone's time axis. What is said of each run against the base run (its verdict,
        whether Compare would rank the two together) comes from the index's entries, taken without waiting for
        the index."""
        advchart, advindex = _module("advchart"), _module("advindex")
        body = _need_dict(body, "an overlay request")
        ids = body.get("runs")
        if not isinstance(ids, list) or not ids or not all(isinstance(item, str) for item in ids):
            raise ApiError("invalid", "runs must be a list of run ids")
        ids = list(dict.fromkeys(ids))
        if len(ids) > advchart.MAX_OVERLAY:
            raise ApiError("invalid", "At most %d runs can be laid over each other, not %d."
                           % (advchart.MAX_OVERLAY, len(ids)))
        base = body.get("base") or ids[0]
        if base not in ids:
            raise ApiError("invalid", "base must be one of the runs")
        zone, lap = body.get("zone"), body.get("lap", "measured")
        if lap not in ("warm", "measured"):
            raise ApiError("invalid", "lap must be warm or measured")
        if isinstance(zone, bool) or not isinstance(zone, int):
            raise ApiError("invalid", "zone must be a zone's number")
        numbers = {name: _finite(body.get(name)) for name in ("step", "from", "to")}
        for name, number in numbers.items():
            if body.get(name) is not None and number is None:
                raise ApiError("invalid", "%s must be a number" % name)
        index = self._advanced_index()
        index.refresh(make=False)
        quiet = self._advanced_quiet()
        base_entry = index.peek(base, self._run_dir(base), read_log=quiet)
        runs = []
        for run_id in ids:
            with _own_files("it cannot be put on a chart with other runs", "the run %s" % run_id):
                folder, found = self._advanced_frames(run_id)
                entry = base_entry if run_id == base else index.peek(run_id, folder, read_log=quiet)
                flown = advchart.pass_of_zone(found, zone, lap)
                cells = next((item for item in entry.get("zones") or []
                              if flown is not None and item.get("pass") == flown["pass"]), None)
                said = {"marked": False, "why": []} if run_id == base \
                    else advindex.against_base(base_entry, entry, zone)
                runs.append({"id": run_id, "frames": found,
                             "camera": {"track": cells.get("camera_track"), "timing": cells.get("camera_timing")}
                             if cells else None,
                             "verdict": (entry.get("run") or {}).get("verdict"),
                             "status": (entry.get("run") or {}).get("status"), "against_base": said,
                             "mode": (entry.get("run") or {}).get("mode")})
        with _own_files("they cannot be put on one chart", "one of these runs"):
            return advchart.overlay(runs, zone, lap, numbers["step"], ids.index(base), numbers["from"],
                                    numbers["to"])

    def advanced_page_get(self, params, query, body):
        return _module("advpage").load(self.cfg)

    def advanced_page_put(self, params, query, body):
        """Save the page's own settings: the whole document. Not refused while a job flies: the page holds its
        saves back during a measured lap."""
        advpage = _module("advpage")
        document = _need_dict(body, "the page's settings")
        with self.lock:
            try:
                saved = advpage.save(self.cfg, document)
            except OSError as error:    # no rights, a full disk: a sentence for the page, and no half-written file
                raise ApiError("refused", advpage.not_written(error))
        return {"settings": saved, "problem": None, "saved": True}

    def advanced_live(self, params, query, body):
        """What is known about the run that flies now (advlive.py). The page asks only while its live view is
        shown; measured=1 also asks for the newest seconds of the frame file, which only a fake-mode run whose
        frame file grows has to give: a real run's file is not looked at while it is recorded. Never refused
        while a job runs: it is for that. It is no task and reads no run folder. The view follows a job's flights:
        while a timed run or Play once is on, the answer is the idle one."""
        after = self.query_value(query, "after") or 0
        try:
            after = max(0, int(after))
        except (TypeError, ValueError):
            raise ApiError("invalid", "after must be a whole number")
        advlive = _module("advlive")
        if self.registry.running(kinds=("timed", "play")):
            # A timed run or Play once holds the PC and opens no feed: the run that flew last is not what happens.
            return advlive.idle(practice=self.fake)
        current = self._job_running()
        return advlive.answer(after, measured=_flag(self.query_value(query, "measured")),
                              estimate_left_s=current.get("estimate_left_s") if current else None, practice=self.fake)

    # ------------------------------------------------------------ settings and data

    def settings_get(self, params, query, body):
        return config.settings_of(self.cfg)

    def settings_put(self, params, query, body):
        body = _need_dict(body, "a settings change")
        moved = [key for key in config.FOLDER_KEYS if key in body]
        if moved:
            raise ApiError("refused", "%s cannot be changed here: \"Move\" in Settings, Folders, moves the runs or the "
                           "library (POST /api/data/move), and step 1 of the setup chooses a new data folder"
                           % " and ".join(moved))
        with self.lock:
            config.save_cfg_settings(self.cfg, body)
        self.forget()
        return config.settings_of(self.cfg)

    def data_move(self, params, query, body):
        body = _need_dict(body)
        what = body.get("what")
        if what not in ("library", "runs"):
            raise ApiError("invalid", "what must be library or runs")
        self._refuse_during_job("Moving a data folder")
        self._refuse_during_tasks("Moving a data folder")
        dest = body.get("dest")
        if dest is None:
            dest = self.bridge.pick_folder(hostbridge.FOLDER_PURPOSES["move_" + what])
            if not dest:
                return {"task": None, "path": None}
        if not isinstance(dest, str) or not os.path.isabs(dest):
            raise ApiError("invalid", "dest must be a full path")
        return self._start("move", _module("library").move_data, self.cfg, what, dest)

    def runtimes_status(self, params, query, body):
        return _module("runtimes").runtimes_status(self.cfg)

    def runtimes_install(self, params, query, body):
        body = _need_dict(body)
        names = body.get("names") or None
        if names is not None and (not isinstance(names, list) or not all(isinstance(name, str) for name in names)):
            raise ApiError("invalid", "names must be a list of runtime names")
        self._refuse_during_job("Downloading runtimes")
        if self.fake:
            return self._start("runtimes", tasks.simulated(what="runtimes %s" % ", ".join(names or ["(needed)"]),
                                                           result={"names": names or []}))
        return self._start("runtimes", _module("runtimes").install_task, self.cfg, names)

    def runtimes_verify(self, params, query, body):
        return _module("runtimes").verify_runtimes(self.cfg)

    def hook(self, params, query, body):
        return _module("vendor").verify_hook_pack(self.cfg)

    def hook_verify(self, params, query, body):
        return _module("vendor").verify_hook_pack(self.cfg)

    def vise(self, params, query, body):
        return _module("vendor").vise_status(self.cfg)

    def vise_install(self, params, query, body):
        self._refuse_during_job("Downloading VISE")
        if self.fake:
            return self._start("vise", tasks.simulated(what="the VISE download"))
        return self._start("vise", _module("vendor").install_vise, self.cfg)

    def virage(self, params, query, body):
        return _module("virage").status(self.cfg)

    def virage_install(self, params, query, body):
        self._refuse_during_job("Downloading VIrage")
        if self.fake:
            return self._start("download", tasks.simulated(what="the VIrage download"))
        return self._start("download", _module("virage").install, self.cfg)

    def virage_check(self, params, query, body):
        # It starts a program and loads a file: not while a benchmark runs. It is no task, so a benchmark that is
        # started while the check runs is not held back. As a task of a heavy kind it would be.
        self._refuse_during_job("The load check of VIrage's file")
        return _module("virage").check_loads(self.cfg)

    def dialog_file(self, params, query, body):
        body = _need_dict(body)
        purpose = body.get("purpose")
        if purpose not in hostbridge.FILE_PURPOSES:
            raise ApiError("invalid", "purpose must be one of %s" % ", ".join(sorted(hostbridge.FILE_PURPOSES)))
        title, filters = hostbridge.FILE_PURPOSES[purpose]
        path = self.bridge.pick_file(title, filters)
        return {"path": path or None, "purpose": purpose}

    def dialog_folder(self, params, query, body):
        body = _need_dict(body)
        purpose = body.get("purpose")
        if purpose not in hostbridge.FOLDER_PURPOSES:
            raise ApiError("invalid", "purpose must be one of %s" % ", ".join(sorted(hostbridge.FOLDER_PURPOSES)))
        path = self.bridge.pick_folder(hostbridge.FOLDER_PURPOSES[purpose])
        return {"path": path or None, "purpose": purpose}

    # ------------------------------------------------------------ the app's own update (WP-J)

    def _kept_update(self):
        """The newer rbench that an earlier check found, as settings.json keeps it, or None. It is only shown: it is
        no check's answer (self._update stays empty), so the next question is really asked and nothing is installed
        from it."""
        kept = self.cfg.get("updates") or {}
        if self.fake or not kept.get("check", True) or not kept.get("found_version"):
            return None
        updates = _optional("updates")
        if updates is None or not hasattr(updates, "kept_answer"):
            return None
        return updates.kept_answer(kept["found_version"], kept.get("found_url"), __version__)

    def _update_summary(self):
        found = self._update
        if not (found or {}).get("version"):        # nothing was asked, or it was not answered
            found = self._kept_update() or found
        if not found:
            return None
        return {"available": bool(found.get("available")), "version": found.get("version"),
                "in_app": bool(found.get("in_app")), "notes_url": found.get("notes_url")}

    def check_app_update(self, force=False):
        """updates.check (WP-J): never in fake mode and never during a run, also when forced (a run must not wait
        for the network or share it): the last answer then, or one that says so."""
        if self.fake:
            self._update = {"available": False, "version": None, "notes_url": None, "installer": None,
                            "in_app": False, "detail": "fake mode: no update check"}
            return self._update
        if self.busy() is not None:
            if self._update is not None:
                return self._update
            return {"available": False, "version": None, "notes_url": None, "installer": None, "in_app": False,
                    "detail": "not during a run: check again when the benchmark or Play once has ended"}
        updates = _optional("updates")
        if updates is None or not hasattr(updates, "check"):
            self._update = {"available": False, "version": None, "notes_url": None, "installer": None,
                            "in_app": False, "detail": "the update check is not part of this build"}
            return self._update
        try:
            self._update = dict(updates.check(__version__, force=force))
        except Exception as error:
            return {"available": False, "version": None, "notes_url": None, "installer": None, "in_app": False,
                    "error": str(error)}
        try:
            kept = {"last_check_utc": events.utc_now()}
            if self._update.get("version"):         # answered; a check that failed takes nothing back
                newer = bool(self._update.get("available"))
                kept.update(found_version=self._update["version"] if newer else None,
                            found_url=self._update.get("notes_url") if newer else None)
            if self.cfg.get("_settings_path"):
                with self.lock:
                    config.save_cfg_settings(self.cfg, {"updates": kept})
        except Exception:
            pass
        return self._update

    def update(self, params, query, body):
        force = _flag(self.query_value(query, "force"))
        if self._update is not None and not force:
            return self._update
        if not ((self.cfg.get("updates") or {}).get("check", True)) and not force:
            return {"available": False, "version": None, "notes_url": None, "installer": None, "in_app": False,
                    "detail": "the update check is switched off in the settings"}
        return self.check_app_update(force=force)

    def update_install(self, params, query, body):
        found = self._update or self.check_app_update()
        if not found.get("available"):
            raise ApiError("refused", "no update is available", status=409)
        if not found.get("in_app"):
            raise ApiError("refused", "this release is installed from its release page: open it, download the "
                           "installer and check its SHA-256", status=409, url=found.get("notes_url"))
        self._refuse_during_job("Installing an update")
        updates = _optional("updates")
        return self._start("download", updates.install_update, found)

    # ------------------------------------------------------------ capture, logs, diagnostics, about

    def capture_status(self, params, query, body):
        return self.capture_state(fresh=True)

    def capture_test(self, params, query, body):
        self._refuse_during_job("The capture test")
        try:
            return _module("capture").check_now(self.cfg, self._owner())
        finally:
            self.forget("capture")

    def capture_cleanup(self, params, query, body):
        self._refuse_during_job("The capture clean-up")
        try:
            return _module("capture").cleanup_leftovers(self.cfg)
        finally:
            self.forget("capture")

    def logs_open(self, params, query, body):
        folder = paths.logs_dir(self.cfg)
        os.makedirs(folder, exist_ok=True)
        self.bridge.open_path(folder)
        return {}

    def diagnostics(self, params, query, body):
        return {"text": _module("export").diagnostics(self.cfg)}

    def _install_or_app_file(self, name):
        for root in (paths.install_root(), paths.app_root()):
            if root and os.path.isfile(os.path.join(root, name)):
                return os.path.join(root, name)
        return None

    def source_url(self):
        """Where the corresponding source is: the first https://github.com/ address in SOURCE.txt of the
        installation, else the pins' (WP-J) source entry; None when neither names one."""
        path = self._install_or_app_file("SOURCE.txt")
        if path:
            try:
                with open(path, "r", encoding="utf-8-sig") as handle:
                    for word in handle.read().split():
                        if hostbridge.allowed_url(word):
                            return word
            except OSError:
                pass
        pins = self._pins()
        url = (pins.get("source") or {}).get("url") if isinstance(pins.get("source"), dict) else pins.get("source")
        return url if hostbridge.allowed_url(url) else None

    def _pins(self):
        module = _optional("pins")
        if module is None or not hasattr(module, "load"):
            return {}
        try:
            found = module.load()
        except Exception:
            return {}
        return found if isinstance(found, dict) else {}

    def about(self, params, query, body):
        pins = self._pins()
        components = []
        for key, name, licence in ABOUT_COMPONENTS:
            pin = pins.get(key) if isinstance(pins.get(key), dict) else {}
            components.append({"id": key, "component": name, "version": pin.get("version"), "licence": licence,
                               "source": pin.get("source") or pin.get("url")})
        commit = pins.get("commit") if isinstance(pins.get("commit"), str) else None
        return {"version": __version__, "licence": LICENCE, "source_url": self.source_url(),
                "components": components, "pins": bool(pins),
                # What tells two builds of one version apart: the commit it was built from, and whether it is a
                # release or a test build.
                "build": {"commit": commit if commit and re.fullmatch(r"[0-9a-f]{40}", commit) else None,
                          "release": bool(pins.get("release")) if pins else None},
                "documents": {"licence": bool(self._install_or_app_file("LICENSE")),
                              "notices": bool(self._install_or_app_file("NOTICE.md"))},
                "warranty": "rbench comes with ABSOLUTELY NO WARRANTY; it is free software under the GNU General "
                            "Public License, version 3 or later."}

    def about_open(self, params, query, body):
        body = _need_dict(body)
        doc = body.get("doc")
        if doc == "source":
            url = self.source_url()
            if not url:
                raise ApiError("not_found", "this build does not name where its source is")
            self.bridge.open_url(url)
            return {}
        name = {"licence": "LICENSE", "notices": "NOTICE.md"}.get(doc)
        if name is None:
            raise ApiError("invalid", "doc must be licence, notices or source")
        path = self._install_or_app_file(name)
        if path is None:
            raise ApiError("not_found", "%s is not part of this build" % name)
        self.bridge.open_path(path)
        return {}

    # ------------------------------------------------------------ the app session

    def startup(self, background=True, cleanup=True, check_updates=True):
        """What the app does once at its start (design 2.1, 4.5, 8.5): remove what a download left when the app was
        closed in the middle of it, end a capture session a crash or a logoff left behind (capture.cleanup_leftovers;
        only where that asks for nothing: fake and direct backends, the broker's clean-up waits for the user because
        it needs the administrator prompt), and, unless switched off or in fake mode, the runner and app update
        checks (never during a run). In a thread when background: the window waits for none of it."""
        if self._started:
            return None
        self._started, now = True, time.time()

        def work():
            if cleanup:
                try:
                    for folder in (_module("library").downloads_dir(self.cfg), _module("updates").updates_dir()):
                        _module("fetch").remove_leftovers(folder, before=now)
                except Exception:               # a file that stays is no trouble
                    pass
                try:
                    capture = _module("capture")
                    backend = capture.choose_backend(self.cfg)[0]
                    if backend in ("fake", "direct"):
                        self.startup_cleanup = capture.cleanup_leftovers(self.cfg)
                except Exception as error:
                    self.startup_cleanup = {"ok": False, "detail": "%s: %s" % (type(error).__name__, error)}
                self.forget("capture")
            if check_updates and not self.fake and (self.cfg.get("updates") or {}).get("check", True) \
                    and self.busy() is None:
                try:
                    _module("library").check_updates(self.cfg, max_age_s=RUNNER_UPDATE_EVERY_S)
                except Exception:
                    pass
                try:
                    if not app_update_checked_recently(self.cfg):
                        self.check_app_update()
                except Exception:
                    pass

        self.startup_cleanup = None
        if not background:
            work()
            return None
        thread = threading.Thread(target=work, name="rbench-startup", daemon=True)
        thread.start()
        return thread

    def shutdown(self, timeout_s=5.0):
        """The app's exit: cancel the tasks (up to timeout_s) and say bye to the capture broker."""
        left = self.registry.cancel_all(timeout_s)
        try:
            capture = _optional("capture")
            if capture is not None and hasattr(capture, "shutdown"):
                capture.shutdown()
        except Exception:
            pass
        return left

    def close_question(self):
        """What the window asks on close (design 2.1): {busy, text}; busy is True while a job or a task runs."""
        busy = self.busy()
        live = self.registry.running(kinds=HEAVY_TASKS)
        if any(task["kind"] == "move" for task in live):
            return {"busy": True, "text": "Cancel the copy of your data and close?"}
        if busy is not None:
            return {"busy": True, "text": "Stop the run and close?"}
        if live:
            return {"busy": True, "text": "Cancel the %s task and close?" % live[0]["kind"]}
        return {"busy": False, "text": None}


def route_table():
    """[(method, pattern)] of ROUTES (what WP-H checks its calls against)."""
    return [(method, pattern) for method, pattern, _name in ROUTES]
