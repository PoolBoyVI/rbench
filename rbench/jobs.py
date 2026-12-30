# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""Jobs: several runs of several runner builds, planned, estimated and run one after another.

A job request (POST /api/jobs, `rbench-cli job <file>`), schema rbench-job-1:

    {"schema": "rbench-job-1",
     "runs": [{"runner": "alder", "build": "rel-v0.7.6-7424562e"}, {"runner": "birch", "build": null}],
     "preset": "a", "zones": "all", "repeats": 3, "warm": true, "order": "interleaved",
     "provider": "shvi", "input": "keys", "label": "after driver update"}

Keys that are left out take the settings' defaults (settings.json `defaults`); a preset of null takes the preset by
graphics vendor (a on NVIDIA, b elsewhere). "interleaved" runs repeat 1 of every runner, then repeat 2, ...;
"grouped" every repeat of one runner, then the next. A job flies with the providers and input methods that
runners.PROVIDER_TRAITS offers to jobs; one that only `rbench-cli run` offers is refused in a plain sentence.

plan() checks a request and answers with the run order, the preflight of each runner and an estimate:

    estimate of a run = start-up (the build's last measured time to the anchor, else 60 s)
                      + first-start shader time when the build never ran in its host folder (last measured, else
                        150 s; once per build, on its first run of the job)
                      + the measured passes (the route's zone durations + 14 s warm-up + 1 s teleport per zone)
                      + the same again with the warm lap
                      + 30 s analysis
    (six zones with the warm lap: about 1,145 s)

start() runs a job on a thread of this process (the API's); run_job_blocking() runs it on the caller's thread (the
command line). Either way: LIVE-JOB.lock is held from the first run to the last, every event goes to
jobs\<job id>\events.jsonl and to the caller's Emitter, jobs\<job id>\job.json says how far it got, and a stop
(request_stop, `rbench-cli stop`, LIVE-RUN.stop) aborts the live run and skips the rest:
job_finished{status: "stopped"}.
"""
import copy
import json
import os
import re
import threading
import time

from . import config, events, fileio, hosts, lock, paths, runners, shots, streamline, weather, winutil

SCHEMA = "rbench-job-1"
PLAN_SCHEMA = "rbench-plan-1"
RECORD_SCHEMA = "rbench-jobrecord-1"
ORDERS = ("interleaved", "grouped")
MAX_RUNS = 12
MAX_REPEATS = config.MAX_REPEATS
REQUEST_KEYS = ("schema", "runs", "preset", "zones", "repeats", "warm", "order", "provider", "input", "label",
                "settings_from", "streamline", "weather", "screenshots")

# The estimate (design 7.3.5).
STARTUP_DEFAULT_S = 60.0
FIRST_START_DEFAULT_S = 150.0
# A runner whose shader cache is still empty builds every pipeline before the world appears. Measured on the first
# live flight of a newly added runner: 715 s to the world (about 10,000 pipelines), against about 60 s afterwards.
COLD_CACHE_EXTRA_S = 660.0
WARMUP_S = 14.0
TELEPORT_S = 1.0
ANALYSIS_S = 30.0
MEASURE_LOOKBACK = 400           # run folders looked at for measured start-up times

EXIT_COMPLETE, EXIT_FAILED, EXIT_USAGE, EXIT_REFUSED, EXIT_STOPPED = 0, 1, 2, 4, 5


class UsageError(ValueError):
    """The request is not a valid job."""


class Busy(Exception):
    """A job, a run or a play already holds the data root."""


class Refused(Exception):
    """The plan's preflight refuses the job (a check failed); .plan holds the plan with its checks."""

    def __init__(self, text, checked=None):
        Exception.__init__(self, text)
        self.plan = checked


_state_lock = threading.Lock()
_current = None                   # the job of this process: dict, see current()


# ---------------------------------------------------------------- the request

def _defaults(cfg):
    return dict(config.default_settings()["defaults"], **((cfg or {}).get("defaults") or {}))


def _zones_text(value):
    if value is None:
        return None
    if isinstance(value, list):
        if not value or not all(isinstance(item, int) and not isinstance(item, bool) for item in value):
            raise UsageError("zones must be \"all\", \"1,2\" or a list of zone numbers")
        return ",".join(str(item) for item in value)
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    if not isinstance(value, str) or not re.fullmatch(r"all|\d+(,\d+)*", value.strip()):
        raise UsageError("zones must be \"all\", \"1,2\" or a list of zone numbers, not %r" % (value,))
    return value.strip()


def _bool(request, key, default):
    value = request.get(key, default)
    if value is None:
        return default
    if not isinstance(value, bool):
        raise UsageError("%s must be true or false" % key)
    return value


def _choice(request, key, default, allowed):
    value = request.get(key) or default
    if value not in allowed:
        raise UsageError("%s must be one of %s, not %r" % (key, ", ".join(allowed), value))
    return value


def _not_for_jobs(request, defaults):
    """UsageError for a provider or an input method that exists but that jobs do not offer (the request's, or
    the default a hand-made configuration names): the window, Setup's flight check and a job file all come
    through here, and only `rbench-cli run` may name such a one."""
    provider = request.get("provider") or defaults.get("provider")
    method = request.get("input") or defaults.get("input")
    if provider in runners.PROVIDERS and provider not in runners.JOB_PROVIDERS:
        raise UsageError("provider %s cannot be used in a job yet. Fly one run with it from the command line: "
                         "rbench-cli run <runner> --provider %s" % (provider, provider))
    if method in runners.INPUT_METHODS and method not in runners.JOB_INPUT_METHODS:
        owner = next(name for name in runners.PROVIDERS if method in runners.traits(name).inputs)
        raise UsageError("input %s cannot be used in a job yet. It goes with provider %s, which flies one run "
                         "from the command line: rbench-cli run <runner> --provider %s" % (method, owner, owner))


def default_preset(cfg):
    """The preset of a job that names none: settings defaults.preset, else by graphics vendor."""
    preset = _defaults(cfg).get("preset")
    if preset:
        return preset
    from . import presets
    return presets.default_preset_name(_gpu_vendor(cfg))


def _gpu_vendor(cfg):
    from . import runone
    if getattr(winutil, "gpu_info", None) is not None:
        return runone.gpu_vendor({})                   # DXGI (WP-D): any vendor, no vendor tool
    if (cfg or {}).get("fake"):
        return None
    try:
        name = (winutil.gpu_query() or {}).get("gpu")
    except Exception:
        name = None
    return runone.gpu_vendor({"gpu": name})


def _nvidia(cfg):
    return _gpu_vendor(cfg) == "nvidia"


def normalize(cfg, request):
    """The request with every key filled in from the settings' defaults; raises UsageError."""
    if not isinstance(request, dict):
        raise UsageError("a job request is a JSON object")
    if request.get("schema", SCHEMA) != SCHEMA:
        raise UsageError("schema must be %s, not %r" % (SCHEMA, request.get("schema")))
    unknown = sorted(key for key in request if key not in REQUEST_KEYS)
    if unknown:
        raise UsageError("unknown key(s) in the job request: %s" % ", ".join(unknown))
    defaults = _defaults(cfg)
    entries = request.get("runs")
    if not isinstance(entries, list) or not entries:
        raise UsageError("runs must name at least one runner: [{\"runner\": \"<id>\", \"build\": null}]")
    if len(entries) > MAX_RUNS:
        raise UsageError("at most %d runner builds per job" % MAX_RUNS)
    runs = []
    for number, entry in enumerate(entries, 1):
        if isinstance(entry, str):
            entry = {"runner": entry}
        if not isinstance(entry, dict) or not isinstance(entry.get("runner"), str) or not entry["runner"]:
            raise UsageError("runs[%d] must be {\"runner\": \"<id>\", \"build\": \"<key>\" or null}" % number)
        extra = sorted(set(entry) - {"runner", "build"})
        if extra:
            raise UsageError("runs[%d]: unknown key(s) %s" % (number, ", ".join(extra)))
        build = entry.get("build")
        if build is not None and (not isinstance(build, str) or not build):
            raise UsageError("runs[%d].build must be a build key or null" % number)
        item = {"runner": entry["runner"], "build": build}
        if item in runs:
            raise UsageError("runs[%d]: %s%s is named twice" % (number, entry["runner"],
                                                                " build %s" % build if build else ""))
        runs.append(item)
    repeats = request.get("repeats", defaults.get("repeats", 3))
    if isinstance(repeats, bool) or not isinstance(repeats, int) or not 1 <= repeats <= MAX_REPEATS:
        raise UsageError("repeats must be a whole number from 1 to %d" % MAX_REPEATS)
    preset = request.get("preset")
    if preset is not None and (not isinstance(preset, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,31}", preset)):
        raise UsageError("preset must be a preset name or null, not %r" % (preset,))
    source = request.get("settings_from")
    if source is not None and (not isinstance(source, str) or not source):
        raise UsageError("settings_from must be a runner id or null, not %r" % (source,))
    if source and preset:
        raise UsageError("a job takes a preset or settings_from, not both")
    label = request.get("label") or ""
    if not isinstance(label, str) or len(label) > 120:
        raise UsageError("label must be text of at most 120 characters")
    sky = request.get("weather")
    if sky is not None and sky not in weather.CHOICES:
        raise UsageError("weather must be one of %s or null (the route's own), not %r"
                         % (", ".join(weather.CHOICES), sky))
    warm = _bool(request, "warm", bool(defaults.get("warm", True)))
    _not_for_jobs(request, defaults)
    pictures = _bool(request, "screenshots", False)
    if pictures and not warm:
        raise UsageError(shots.NEEDS_WARM)
    return {"schema": SCHEMA, "runs": runs, "preset": preset or None,
            "zones": _zones_text(request.get("zones")) or _zones_text(defaults.get("zones")) or "all",
            "repeats": repeats, "warm": warm,
            "order": _choice(request, "order", defaults.get("order", "interleaved"), ORDERS),
            "provider": _choice(request, "provider", defaults.get("provider", "shvi"), runners.JOB_PROVIDERS),
            "input": _choice(request, "input", defaults.get("input", "keys"), runners.JOB_INPUT_METHODS),
            "label": label, **({"settings_from": source} if source else {}), **({"weather": sky} if sky else {}),
            **({"screenshots": True} if pictures else {}),
            **({"streamline": "always"} if _choice(request, "streamline", "runner", streamline.CHOICES) == "always"
               else {})}


# ---------------------------------------------------------------- measured times

def _run_records(cfg, limit=MEASURE_LOOKBACK):
    """run.json of the newest run folders, newest first."""
    root = paths.runs_dir(cfg)
    try:
        names = sorted((name for name in os.listdir(root) if os.path.isdir(os.path.join(root, name))),
                       reverse=True)[:limit]
    except OSError:
        return
    for name in names:
        try:
            with open(os.path.join(root, name, "run.json"), "r", encoding="utf-8") as handle:
                record = json.load(handle)
        except (OSError, ValueError):
            continue
        if isinstance(record, dict):
            yield record


def cold_cache(cfg, definition):
    """True when a library runner has no shader cache yet (no folder, or an empty one): its next run builds every
    pipeline first and may still build some during the laps, so it is slow and likely not to count."""
    if getattr(definition, "kind", None) != "library" or cfg.get("fake"):
        return False
    from . import runone
    try:
        folder = runone.cache_dir_of(cfg, definition)
        return bool(folder) and (not os.path.isdir(folder) or not os.listdir(folder))
    except (OSError, KeyError, ValueError):
        return False


def measured_startup(cfg, runner_id, build_key):
    """(start-up s, first-start extra s) measured in earlier runs of this build: the time from the runner's
    start to the plugin's first event, of the newest normal start and of the newest first start of a host. None
    for what was never measured. Only flights from a save are read, because that is what a job flies."""
    normal = first = None
    for record in _run_records(cfg):
        block = record.get("runner") or {}
        if block.get("name") != runner_id or ((record.get("build") or {}).get("key") != build_key):
            continue
        if runners.start_of_run(record) != runners.START_SAVE:
            continue                    # a job flies from a save: a new game's start-up is another length
        timeline = record.get("timeline_qpc") or {}
        hz = record.get("qpc_hz") or 0
        start, anchor = timeline.get("runner_started") or 0, timeline.get("first_event") or 0
        if not hz or not start or anchor <= start:
            continue
        seconds = (anchor - start) / float(hz)
        speed = ((record.get("fake") or {}).get("speed") or 1.0) if "fake" in (record.get("flags") or []) else 1.0
        seconds *= float(speed)
        if block.get("host_first_start"):
            first = seconds if first is None else first
        else:
            normal = seconds if normal is None else normal
        if normal is not None and first is not None:
            break
    extra = None if first is None else max(0.0, first - (normal if normal is not None else STARTUP_DEFAULT_S))
    return normal, extra


def never_started(cfg, definition, provider):
    """True when this build has never been started from its host folder (its first start is slow)."""
    try:
        if cfg.get("fake"):
            record = hosts.read_record(os.path.join(config.hosts_dir(cfg), "fake-%s-%s" % (
                definition.name, hosts.host_provider(provider))))
            return not record or not record.get("starts")
        from . import runone
        status = runone._host_status(cfg, definition, provider)
    except Exception:
        return True
    return status.get("state") in ("missing", "stale", "error", "no-source") or not status.get("starts")


def pass_seconds(route_data, zone_list):
    """The measured passes of one lap: the zones' durations plus warm-up and teleport per zone."""
    chosen = zone_list if zone_list else list(range(1, len(route_data["zones"]) + 1))
    return sum(float(route_data["zones"][number - 1]["duration_s"]) + WARMUP_S + TELEPORT_S for number in chosen)


# ---------------------------------------------------------------- the plan

def _order(runs, repeats, order):
    if order == "grouped":
        return [(item, repeat) for item in runs for repeat in range(1, repeats + 1)]
    return [(item, repeat) for repeat in range(1, repeats + 1) for item in runs]


def plan(cfg, request, preflight=True, closing_s=0.0):
    """The checked job: {"schema", "request" (normalized), "runs" [...], "estimate_s", "preflight" [...],
    "ok", "problems"}. Raises UsageError for a request that cannot be a job (unknown runner or build,
    wrong keys, unknown preset). closing_s: as in runone.preflight, once for all runners."""
    from . import presets, route, runone
    wanted = normalize(cfg, request)
    own = None
    if wanted.get("settings_from"):
        from . import mysettings
        try:
            fallback = default_preset(cfg)
            own = mysettings.make(cfg, wanted["settings_from"], fallback if fallback in ("a", "b") else "b")
        except (mysettings.NoSettings, presets.PresetError, OSError) as error:
            raise UsageError(str(error))
    preset_name = own["name"] if own else wanted["preset"] or default_preset(cfg)
    mine = preset_name.startswith("mine-")
    try:
        preset = presets.load_own(cfg, preset_name) if mine else presets.load_preset(preset_name)
    except Exception as error:
        raise UsageError("preset %r cannot be loaded: %s" % (preset_name, error))
    try:
        route_data = weather.applied(route.load_route(runners.ROUTE_NAME), wanted.get("weather"))
        zone_list = route.parse_zones(wanted["zones"], route_data)
        route.plan_passes(route_data, zone_list, wanted["warm"])
    except route.RouteError as error:
        raise UsageError(str(error))
    definitions = []
    for item in wanted["runs"]:
        try:
            definitions.append(runners.resolve(cfg, item["runner"], item["build"]))
        except KeyError as error:
            raise UsageError(str(error))
    lap = pass_seconds(route_data, zone_list)
    order = _order(list(zip(wanted["runs"], definitions)), wanted["repeats"], wanted["order"])
    seen_builds, cold_seen = set(), set()
    planned, total = [], 0.0
    for index, ((item, definition), repeat) in enumerate(order, 1):
        provider = wanted["provider"]
        key = (definition.name, definition.build_key)
        normal, extra = measured_startup(cfg, definition.name, definition.build_key)
        startup = normal if normal is not None else STARTUP_DEFAULT_S
        first = key not in seen_builds and never_started(cfg, definition, provider)
        first_extra = (extra if extra is not None else FIRST_START_DEFAULT_S) if first else 0.0
        # Only the first run of a runner in the job meets the empty cache: it fills it for the ones after.
        cold = definition.name not in cold_seen and cold_cache(cfg, definition)
        cold_seen.add(definition.name)
        if cold:
            first_extra = max(first_extra, COLD_CACHE_EXTRA_S)
        seen_builds.add(key)
        estimate = startup + first_extra + lap * (2 if wanted["warm"] else 1) + ANALYSIS_S
        total += estimate
        planned.append({"index": index, "runner": definition.name, "display_name": definition.display_name,
                        "profile": definition.profile.name, "build": definition.build_key,
                        "build_label": runners.build_label(definition), "repeat": repeat, "preset": preset_name,
                        "zones": list(zone_list), "weather": route_data.get("chosen_weather"),
                        "warm": wanted["warm"], "provider": provider,
                        "input": wanted["input"], "first_start": bool(first),
                        "cold_cache": bool(cold),
                        "estimate_s": round(estimate)})
    from . import differences
    unlike = differences.of_job(cfg, definitions, preset, own_preset=mine, always=bool(wanted.get("streamline")),
                               nvidia=_nvidia(cfg), flight_weather=route_data.get("chosen_weather"))
    checks, problems = [], []
    if preflight:
        done = set()
        for definition in definitions:
            if definition.name in done:
                continue
            done.add(definition.name)
            found = runone.preflight(cfg, definition, wanted["provider"], closing_s=closing_s)
            closing_s = 0.0
            checks.append({"runner": definition.name, "checks": found})
            problems += ["%s: %s: %s" % (definition.display_name, check["id"], check["detail"])
                         for check in runone.refusals(found)]
    return {"schema": PLAN_SCHEMA, "request": wanted, "preset": preset_name, "preset_title": preset.get("title"),
            "own_settings": own, "differences": unlike,
            "runs": planned, "estimate_s": round(total), "preflight": checks, "ok": not problems,
            "problems": problems}


# ---------------------------------------------------------------- running a job

def new_job_id():
    return "J" + winutil.utc_stamp()


def job_dir(cfg, job_id):
    return os.path.join(paths.jobs_dir(cfg), job_id)


def _write_record(job):
    folder = job["dir"]
    os.makedirs(folder, exist_ok=True)
    record = {key: copy.deepcopy(job[key]) for key in ("id", "status", "request", "plan", "runs", "started_utc",
                                                        "finished_utc", "stop")}
    record["schema"] = RECORD_SCHEMA
    temporary = os.path.join(folder, "job.json.tmp")
    with open(temporary, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(record, handle, indent=1)
        handle.write("\n")
    fileio.replace(temporary, os.path.join(folder, "job.json"))


def _busy_reason(cfg):
    with _state_lock:
        if _current is not None and _current.get("status") == "running":
            return "job %s is running" % _current["id"]
    held = lock.busy(cfg["work_dir"])
    if held is not None:
        return lock.words(held["info"])
    state, info = lock.lock_state(lock.lock_path(cfg["work_dir"]))
    if state == "live":
        return lock.words(info)
    return None


def current():
    """The job of this process while it runs (or the last one, with its final status): {job, status, plan, index,
    run, started_utc, estimate_left_s}; None when there was none."""
    with _state_lock:
        job = _current
        if job is None:
            return None
        left = sum(item["estimate_s"] for item in job["plan"]["runs"][max(0, job["index"] - 1):])
        if job["status"] == "running" and job.get("run_started") is not None:
            left -= min(time.perf_counter() - job["run_started"], job["plan"]["runs"][job["index"] - 1]["estimate_s"]
                        if job["index"] else 0)
        return {"job": job["id"], "status": job["status"], "plan": copy.deepcopy(job["plan"]),
                "index": job["index"], "of": len(job["plan"]["runs"]), "run": job.get("run_id"),
                "started_utc": job["started_utc"],
                "estimate_left_s": max(0, round(left)) if job["status"] == "running" else 0}


def request_stop(cfg, force=False, by="user", origin=None):
    """Stop the live job and run: the stop marker for the live run (any process), and this process's job skips the
    rest. force: the runner is ended at once (no settle, short close wait). origin: where the stop was asked, in
    words, for the run's record (lock.write_stop). Returns {"stopping", "job", "force"}."""
    lock.write_stop(cfg["work_dir"], by=by, force=force, origin=origin)
    with _state_lock:
        job = _current if _current is not None and _current["status"] == "running" else None
        if job is not None:
            job["stop_event"].set()
            job["stop"] = {"by": by, "force": bool(force), "utc": winutil.utc_iso()}
    return {"stopping": job is not None or lock.busy(cfg["work_dir"]) is not None, "job": job["id"] if job else None,
            "force": bool(force)}


def _prepare_job(cfg, request, emitter, out, closing_s=0.0):
    """Plan, lock and set up a job; returns the job dict. Raises UsageError, Busy."""
    global _current
    try:
        config.ensure_data_root(cfg)
    except OSError:
        pass                                    # preflight names the missing work folder
    reason = _busy_reason(cfg)
    if reason:
        raise Busy(reason)
    checked = plan(cfg, request, closing_s=closing_s)
    if not checked["ok"]:
        raise Refused("refused at preflight: " + "; ".join(checked["problems"]), checked)
    reason = _busy_reason(cfg)
    if reason:
        raise Busy(reason)
    job_id = new_job_id()
    folder = job_dir(cfg, job_id)
    while os.path.exists(folder):
        time.sleep(1.05)
        job_id = new_job_id()
        folder = job_dir(cfg, job_id)
    job_lock = lock.JobLock(cfg["work_dir"])
    try:
        job_lock.acquire({"job": job_id})
    except lock.LockHeld as error:
        raise Busy(lock.words(error.info))
    own_emitter = emitter is None
    emitter = emitter if emitter is not None else events.Emitter()
    emitter.attach(os.path.join(folder, "events.jsonl"), job_id)
    job = {"id": job_id, "dir": folder, "status": "running", "request": checked["request"], "plan": checked,
           "runs": [dict(item, run_id=None, status="planned", exit_code=None) for item in checked["runs"]],
           "started_utc": winutil.utc_iso(), "finished_utc": None, "stop": None, "index": 0, "run_id": None,
           "run_started": None, "stop_event": threading.Event(), "lock": job_lock, "emitter": emitter,
           "own_emitter": own_emitter, "out": out}
    with _state_lock:
        if _current is not None and _current.get("status") == "running":
            job_lock.release()
            emitter.detach()
            raise Busy("job %s is running" % _current["id"])
        _current = job
    lock.clear_stop(cfg["work_dir"])
    _write_record(job)
    return job


def _stop_wanted(cfg, job):
    if job["stop_event"].is_set():
        return True
    request = lock.read_stop(cfg["work_dir"])
    if request is not None:
        job["stop"] = job["stop"] or dict(request)
        return True
    return False


def _execute(cfg, job):
    """Run the planned runs; returns the job's exit code. Always releases the lock and finishes job.json."""
    from . import runone
    emitter = job["emitter"]
    checked = job["plan"]
    request = job["request"]
    status, code = "complete", EXIT_COMPLETE
    try:
        emitter.emit("job_started", runs=[{"index": item["index"], "runner": item["runner"], "build": item["build"],
                                           "preset": item["preset"], "zones": item["zones"], "warm": item["warm"],
                                           "repeat": item["repeat"]} for item in checked["runs"]],
                     estimate_s=checked["estimate_s"])
        total = len(checked["runs"])
        for item, entry in zip(checked["runs"], job["runs"]):
            if _stop_wanted(cfg, job):
                status, code = "stopped", EXIT_STOPPED
                break
            with _state_lock:
                job["index"] = item["index"]
                job["run_started"] = time.perf_counter()
            entry["status"] = "running"
            _write_record(job)
            result = runone.run(cfg, item["runner"], preset_name=item["preset"], zones=request["zones"],
                                warm=item["warm"], provider=item["provider"],
                                input_method=item["input"], label=request["label"],
                                out=job["out"], build=item["build"], emit=emitter,
                                **({"streamline": request["streamline"]} if request.get("streamline") else {}),
                                **({"flight_weather": request["weather"]} if request.get("weather") else {}),
                                **({"screenshots": True} if request.get("screenshots") else {}),
                                job={"id": job["id"], "index": item["index"], "of": total, "repeat": item["repeat"]})
            run_id = _latest_run_of(cfg, job["id"], item["index"])
            entry.update(run_id=run_id, exit_code=result,
                         status={0: "complete", 1: "failed", 2: "refused", 3: "incomplete", 4: "refused",
                                 5: "aborted"}.get(result, "failed"))
            with _state_lock:
                job["run_id"] = run_id
            _write_record(job)
            if result == 5:
                status, code = "stopped", EXIT_STOPPED
                if job["stop"] is None:
                    job["stop"] = {"by": "run", "force": False, "utc": winutil.utc_iso()}
                break
            if result in (2, 4) and not _stop_wanted(cfg, job):     # Stop ends the wait of a run (runone.preflight)
                status, code = "failed", EXIT_FAILED
                emitter.emit("error", code="run_refused", message="run %d of %d (%s) was refused; the job ends" % (
                    item["index"], total, item["runner"]))
                break
            if _stop_wanted(cfg, job):
                status, code = "stopped", EXIT_STOPPED
                break
    except BaseException as error:
        status, code = "failed", EXIT_FAILED
        try:
            emitter.emit("error", code="job_error", message="%s: %s" % (type(error).__name__, error))
        except Exception:
            pass
        if not isinstance(error, Exception):
            raise
    finally:
        for entry in job["runs"]:
            if entry["status"] in ("planned", "running"):
                entry["status"] = "skipped"
        with _state_lock:
            job["status"] = status
            job["finished_utc"] = winutil.utc_iso()
        # The request belongs to this job (its runs leave it in place, runone._cleanup): it goes with the job,
        # however the job ended.
        lock.clear_stop(cfg["work_dir"])
        try:
            emitter.emit("job_finished", status=status, runs=[entry["run_id"] for entry in job["runs"]
                                                               if entry["run_id"]],
                         skipped=sum(1 for entry in job["runs"] if entry["status"] == "skipped"))
        finally:
            try:
                _write_record(job)
            finally:
                job["lock"].release()
                if job["own_emitter"]:
                    emitter.close()
                else:
                    emitter.detach()
    return code


def _latest_run_of(cfg, job_id, index):
    """The run folder of run `index` of the job (its run.json names the job), or None when it made none."""
    for record in _run_records(cfg, limit=20):
        block = record.get("job") or {}
        if block.get("id") == job_id and block.get("index") == index:
            return record.get("id")
    return None


def start(cfg, request, emitter, owner_hwnd=None, out=None):
    """Plan and start a job on a thread of this process; returns the job id. Raises UsageError (the request),
    Refused (a preflight check failed) and Busy (a job, run or play holds the data root). owner_hwnd: the window an
    elevation prompt belongs to (kept with the job for the capture broker)."""
    job = _prepare_job(cfg, request, emitter, out)
    job["owner_hwnd"] = owner_hwnd
    thread = threading.Thread(target=_execute, args=(cfg, job), name="rbench-job-%s" % job["id"], daemon=True)
    job["thread"] = thread
    thread.start()
    return job["id"]


def wait(timeout_s=None):
    """Wait for the job thread of start(); True when no job runs any more."""
    with _state_lock:
        job = _current
    thread = (job or {}).get("thread")
    if thread is not None:
        thread.join(timeout_s)
        return not thread.is_alive()
    return True


def run_job_blocking(cfg, request, emitter=None, out=None):
    """Plan and run a job on this thread (`rbench-cli job`). Returns 0 complete, 1 failed, 2 wrong request,
    4 refused (busy or preflight), 5 stopped. A script may have ended another job just now, so a runner that is still
    closing is waited for."""
    from . import runone
    try:
        job = _prepare_job(cfg, request, emitter, out, runone.CLOSING_WAIT_S)
    except UsageError as error:
        if emitter is not None:
            emitter.emit("error", code="usage", message=str(error))
        return EXIT_USAGE
    except Refused as error:
        if emitter is not None:
            emitter.emit("error", code="refused", message=str(error))
        return EXIT_REFUSED
    except Busy as error:
        if emitter is not None:
            emitter.emit("error", code="busy", message=str(error))
        return EXIT_REFUSED
    return _execute(cfg, job)


def read_record(cfg, job_id):
    """job.json of a job, or None."""
    try:
        with open(os.path.join(job_dir(cfg, job_id), "job.json"), "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return None
