# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""Hosts: the private copy of a runner build that a run starts.

A library build (rbench.library) is immutable: its payload holds the program, its shader-replace folder and what
else it shipped. A run never starts it there, because the provider's files (the proxy, the hook, the plugin) are
put beside the program for the run. So each build gets one stable host folder per provider that has a host of its
own (a provider may use another's: the `host` of its row in runners.PROVIDER_TRAITS; host_provider maps the name
here and nowhere else, so that no caller can make or look for a folder under the wrong name):

    <library>\runners\<runner id>\hosts\<build key>-<host provider>\
        <the payload: the program under its own name, shader-replace\, pipeline-lists\, D3D12\, DLLs>
        D3D12\D3D12Core.dll        from the shared runtime when the payload has none (design 4.3)
        .rbench-host.json          the record: build key, exe SHA-256, where D3D12 came from, starts

The folder stays the same as long as the build exists, because runners of the family hash the host path, the exe
bytes, D3D12Core.dll and the shader paths into their warm-cache identity: a new host path costs one slow start (design
4.3). sync_host copies only when there is no host, when the program or the D3D12 runtime in it no longer match, or
when forced, and it never writes outside the runner's hosts folder.

    sync_host(cfg, runner_id, build_key, provider, force=False) -> record (+ copied_now, version, dlss_dir, ...)
    host_status(cfg, runner_id, build_key, provider)            -> {state, detail, host_dir, record, starts}
    host_dirs(cfg)                                              -> every host folder (library and old form)
    payload_problem(cfg, runner_id, build_key)                  -> None, or why the payload differs from build.json
    host_problem(cfg, runner_id, build_key, provider)           -> None, or why the host is not an exact copy
    host_provider(provider)                                     -> the provider whose host folder that one uses

A runner of an old configuration file (bench.py --config with runners.<name>.exe) still works through the
three-argument form sync_host(cfg, name, provider) / host_status(cfg, name, provider): its host is
<work_dir>\hosts\<name>-<host provider>, copied from the configured exe's folder as before.
"""
import hashlib
import json
import os
import shutil
import subprocess

from . import config, events, fileio, paths, runners, winutil

RECORD_NAME = ".rbench-host.json"
RECORD_SCHEMA = "rbench-host-1"
SHADER_REPLACE = "shader-replace"
D3D12_FOLDER = "D3D12"
D3D12_CORE = "D3D12Core.dll"


class HostError(Exception):
    pass


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def tree_digest(entries):
    """One SHA-256 for a set of files given as (relative path, size, sha256)."""
    text = "".join("%s\t%d\t%s\n" % entry for entry in sorted(entries))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def tree_sha256(folder, only=None):
    """One hash for a folder tree: SHA-256 over the lines "<relative path with
    forward slashes>\\t<size>\\t<sha256 of the file>\\n", sorted. It is the
    method of the vendor manifest's save hash, so that equal trees give equal
    values in both places. only, a relative path prefix with forward slashes,
    limits the hash to that part of the tree."""
    entries = []
    for root, _, files in os.walk(folder):
        for name in files:
            full = os.path.join(root, name)
            relative = os.path.relpath(full, folder).replace("\\", "/")
            if only is None or relative.startswith(only):
                entries.append((relative, os.path.getsize(full), sha256_file(full)))
    return tree_digest(entries)


def read_record(folder):
    try:
        with open(os.path.join(folder, RECORD_NAME), "r", encoding="utf-8") as handle:
            record = json.load(handle)
    except (OSError, ValueError):
        return None
    return record if isinstance(record, dict) else None


def _write_record(folder, record):
    temporary = os.path.join(folder, RECORD_NAME + ".tmp")
    with open(temporary, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(record, handle, indent=1)
    fileio.replace(temporary, os.path.join(folder, RECORD_NAME))


def start_count(record):
    """How often runs have started the runner from this host since it was copied."""
    count = (record or {}).get("starts")
    return count if isinstance(count, int) and count > 0 else 0


def note_start(folder, run_id):
    """Count one start of the runner from this host in its record. The first
    start of a new host is slow: the runner describes its pipelines again while
    the game waits at its loading screen. Returns the number of earlier starts;
    a host without a record (a fake one) counts as started before."""
    record = read_record(folder)
    if record is None:
        return None
    earlier = start_count(record)
    now = winutil.utc_iso()
    record["starts"] = earlier + 1
    record.setdefault("first_started_utc", now)
    record["last_started_utc"] = now
    record["last_run"] = run_id
    _write_record(folder, record)
    return earlier


def _folder_size(folder):
    count = size = 0
    for root, _, files in os.walk(folder):
        count += len(files)
        size += sum(os.path.getsize(os.path.join(root, item)) for item in files)
    return count, size


def _remove_tree(folder, hosts_root):
    if not winutil.path_is_under(folder, hosts_root):
        raise HostError("refusing to remove %s: it is not inside %s" % (folder, hosts_root))
    if os.path.isdir(folder):
        shutil.rmtree(folder)


def host_provider(provider):
    """The provider whose host folder a run of `provider` uses: its own name, unless its row in
    runners.PROVIDER_TRAITS names another's. A name that is no provider comes back as it is (a folder some caller
    names for a purpose of its own). Every host folder name is built with this, and a host's record names the
    provider the folder belongs to."""
    row = runners.PROVIDER_TRAITS.get(provider) if isinstance(provider, str) else None
    return row.host if row is not None else provider


def _is_configured_call(build_key, provider):
    """True for the old three-argument form (cfg, runner name, provider): build keys are never provider names."""
    return provider is None and build_key in runners.PROVIDERS


# ---------------------------------------------------------------- library builds

def _library():
    from . import library
    return library


def host_dir(cfg, runner_id, build_key, provider=None):
    """The host folder of a library build and provider; host_dir(cfg, name, provider) for a runner of an old
    configuration file. The folder is named after the provider's host provider (host_provider)."""
    if _is_configured_call(build_key, provider):
        return os.path.join(config.hosts_dir(cfg), "%s-%s" % (runner_id, host_provider(build_key)))
    return os.path.join(_library().hosts_dir(cfg, runner_id), "%s-%s" % (build_key, host_provider(provider)))


def _path_problems(folder):
    """The path rules of a host folder (design 2.5, paths.check_path): plain ASCII, no space, at most 150
    characters."""
    return paths.check_path(folder, "host")


def host_dirs(cfg):
    """Every host folder there is: the library builds' (<library>\\runners\\<id>\\hosts\\<key>-<provider>) and those
    of runners of an old configuration file (<work_dir>\\hosts\\<name>-<provider>). For clean-ups that must reach
    every host, such as taking a provider's leftover files out after a crash."""
    library = _library()
    found = []
    roots = [config.hosts_dir(cfg)] if (cfg or {}).get("work_dir") else []
    roots += [library.hosts_dir(cfg, runner_id) for runner_id in library.runner_ids(cfg)]
    for root in roots:
        if not os.path.isdir(root):
            continue
        for name in sorted(os.listdir(root)):
            folder = os.path.join(root, name)
            if os.path.isdir(folder) and not os.path.islink(folder):
                found.append(folder)
    return found


def d3d12_runtime_dir(cfg):
    """The shared Direct3D 12 runtime folder when it is installed (rbench.runtimes, WP-E1), else None."""
    try:
        from . import runtimes
        return runtimes.runtime_paths(cfg).get("d3d12_dir")
    except Exception:              # pins unreadable or the module missing: the caller says the runtime is missing
        return None


def _shader_replace_dir(folder):
    """The host's shader-replace, or None: newer programs of the family have none. Runs name it to the runner only
    when it is there (runone.build_env)."""
    path = os.path.join(folder, SHADER_REPLACE)
    return path if os.path.isdir(path) else None


def shared_runtime_paths(cfg):
    """{dlss_dir, streamline_dir} of the shared runtimes (None when not needed or not installed): runs pass them
    as <P>_DLSS_PATH and <P>_STREAMLINE_DIR (design 4.3)."""
    try:
        from . import runtimes
        found = runtimes.runtime_paths(cfg)
    except Exception:
        found = {}
    return {"dlss_dir": found.get("dlss_dir"), "streamline_dir": found.get("streamline_dir")}


def _build_parts(cfg, runner_id, build_key):
    """(build record, payload folder, exe path in the payload); HostError when the build is not usable."""
    library = _library()
    try:
        build = library.get_build(cfg, runner_id, build_key)
    except (KeyError, ValueError) as error:
        raise HostError(str(error.args[0]) if error.args else "unknown build %s of %s" % (build_key, runner_id))
    payload = library.payload_dir(cfg, runner_id, build_key)
    exe_block = build.get("exe") or {}
    relative = exe_block.get("path") or exe_block.get("name")
    if not relative or not exe_block.get("sha256"):
        raise HostError("build %s of %s has no program in its record" % (build_key, runner_id))
    exe = os.path.join(payload, *str(relative).replace("\\", "/").split("/"))
    if not winutil.path_is_under(exe, payload):
        raise HostError("build %s of %s names a program outside its payload" % (build_key, runner_id))
    return build, payload, exe


def _d3d12_plan(cfg, payload):
    """Where the host's D3D12\\ comes from: ("payload", None, None) when the build shipped one, ("runtime", folder,
    sha256 of its D3D12Core.dll) for the shared runtime, or ("missing", None, None)."""
    shipped = os.path.join(payload, D3D12_FOLDER, D3D12_CORE)
    if os.path.isfile(shipped):
        return "payload", None, None
    folder = d3d12_runtime_dir(cfg)
    core = os.path.join(folder, D3D12_CORE) if folder else None
    if core and os.path.isfile(core):
        return "runtime", folder, sha256_file(core)
    return "missing", None, None


def _library_status(cfg, runner_id, build_key, provider):
    result = {"state": "missing", "detail": "", "host_dir": None, "record": None, "starts": 0}
    try:
        folder = host_dir(cfg, runner_id, build_key, provider)
        result["host_dir"] = folder
        build, payload, exe = _build_parts(cfg, runner_id, build_key)
    except (HostError, KeyError, ValueError) as error:
        result.update(state="no-source", detail=str(error))
        return result
    expected = build["exe"]["sha256"]
    if not os.path.isfile(exe):
        result.update(state="no-source", detail="the program of build %s is missing from the library" % build_key)
        return result
    record = read_record(folder)
    host_exe = os.path.join(folder, os.path.relpath(exe, payload))
    if record is None or not os.path.isfile(host_exe):
        result["detail"] = "no host for build %s yet; the run copies it" % build_key
        return result
    result["record"] = record
    result["starts"] = start_count(record)
    source, _runtime, runtime_sha = _d3d12_plan(cfg, payload)
    recorded = record.get("d3d12") or {}
    if record.get("build_key") != build_key or record.get("exe_sha256") != expected:
        result.update(state="stale", detail="the host holds another program than build %s" % build_key)
    elif sha256_file(host_exe) != expected:
        result.update(state="stale", detail="the host's program differs from its record")
    elif source == "runtime" and recorded.get("sha256") != runtime_sha:
        result.update(state="stale", detail="the shared Direct3D 12 runtime changed since the copy")
    elif source == "missing" and recorded.get("source") != "payload":
        result.update(state="stale", detail="the shared Direct3D 12 runtime is not installed")
    else:
        result.update(state="current", detail="copy of %s" % events.utc_words(record.get("copied_utc", "?")))
    return result


def _files_of(folder):
    """{relative path with forward slashes, lower case: (relative path as it is, full path)} of every file under
    folder."""
    found = {}
    for root, _dirs, names in os.walk(folder):
        for name in names:
            path = os.path.join(root, name)
            relative = os.path.relpath(path, folder).replace("\\", "/")
            found[relative.lower()] = (relative, path)
    return found


def payload_problem(cfg, runner_id, build_key):
    """Why the payload of a library build no longer is what was added, or None: its tree hash (relative path, size
    and SHA-256 of every file) must equal payload_tree_sha256 of build.json."""
    build, payload, _exe = _build_parts(cfg, runner_id, build_key)
    recorded = build.get("payload_tree_sha256") or (build.get("payload") or {}).get("tree_sha256")
    if not recorded:
        return "build %s of %s has no payload hash in its record" % (build_key, runner_id)
    entries = [(relative, os.path.getsize(path), sha256_file(path)) for relative, path in _files_of(payload).values()]
    if tree_digest(entries) != recorded:
        return "the files of build %s of %s changed since it was added" % (build_key, runner_id)
    return None


def host_problem(cfg, runner_id, build_key, provider):
    """Why the host of a library build is not exactly what sync_host makes of it, or None: it must hold the
    payload's files, D3D12\\ from the shared runtime when the payload has none, its record and nothing else, each
    file with the SHA-256 of its source. Checked before a program of the host is started with administrator rights
    (library.apply_nvprofile), after payload_problem."""
    _build, payload, _exe = _build_parts(cfg, runner_id, build_key)
    folder = host_dir(cfg, runner_id, build_key, provider)
    if not os.path.isdir(folder):
        return "there is no host for build %s yet" % build_key
    expected = {key: path for key, (_relative, path) in _files_of(payload).items()}
    source, runtime, _runtime_sha = _d3d12_plan(cfg, payload)
    if source == "runtime":
        for name in os.listdir(runtime):
            path = os.path.join(runtime, name)
            if os.path.isfile(path) and not name.startswith("."):
                expected[("%s/%s" % (D3D12_FOLDER, name)).lower()] = path
    found = _files_of(folder)
    found.pop(RECORD_NAME.lower(), None)
    extra = sorted(found[key][0] for key in set(found) - set(expected))
    if extra:
        return "the host holds files that are not part of build %s: %s" % (build_key, ", ".join(extra[:5]))
    missing = sorted(key for key in set(expected) - set(found))
    if missing:
        return "the host lacks files of build %s: %s" % (build_key, ", ".join(missing[:5]))
    changed = sorted(found[key][0] for key in expected if sha256_file(found[key][1]) != sha256_file(expected[key]))
    if changed:
        return "files of the host differ from build %s: %s" % (build_key, ", ".join(changed[:5]))
    return None


def _library_sync(cfg, runner_id, build_key, provider, force):
    if provider not in runners.PROVIDERS:
        raise HostError("unknown provider %r" % provider)
    provider = host_provider(provider)      # from here on the folder's owner: the record names it
    library = _library()
    build, payload, exe = _build_parts(cfg, runner_id, build_key)
    expected = build["exe"]["sha256"]
    if not os.path.isfile(exe):
        raise HostError("the program of build %s of %s is missing from the library: remove the build and add it "
                        "again" % (build_key, runner_id))
    hosts_root = library.hosts_dir(cfg, runner_id)
    folder = host_dir(cfg, runner_id, build_key, provider)
    problems = _path_problems(folder)
    if problems:
        raise HostError("the host folder %s breaks the path rules: %s; step 1 of the setup offers a folder that works"
                        % (folder, "; ".join(problems)))
    relative = os.path.relpath(exe, payload)
    host_exe = os.path.join(folder, relative)
    source, runtime, runtime_sha = _d3d12_plan(cfg, payload)
    if source == "missing":
        raise HostError("the Direct3D 12 runtime is not installed and build %s ships none: install it in Settings > "
                        "Runtimes (or the setup's Runtimes step)" % build_key)
    record = read_record(folder)
    recorded = (record or {}).get("d3d12") or {}
    current = (not force and record is not None and record.get("build_key") == build_key
               and record.get("exe_sha256") == expected and os.path.isfile(host_exe)
               and recorded.get("source") == source and (source != "runtime" or recorded.get("sha256") == runtime_sha)
               and sha256_file(host_exe) == expected)
    if not current:
        if sha256_file(exe) != expected:
            raise HostError("the program of build %s of %s no longer matches its record: remove the build and add "
                            "it again" % (build_key, runner_id))
        os.makedirs(hosts_root, exist_ok=True)
        _remove_tree(folder, hosts_root)
        shutil.copytree(payload, folder)
        d3d12 = {"source": source, "sha256": runtime_sha}
        if source == "runtime":
            target = os.path.join(folder, D3D12_FOLDER)
            os.makedirs(target, exist_ok=True)
            for name in sorted(os.listdir(runtime)):
                path = os.path.join(runtime, name)
                if os.path.isfile(path) and not name.startswith("."):
                    shutil.copy2(path, os.path.join(target, name))
            d3d12["version"] = os.path.basename(os.path.normpath(runtime))
        count, size = _folder_size(folder)
        if sha256_file(host_exe) != expected:
            raise HostError("the copied program does not match build %s: %s" % (build_key, host_exe))
        record = {
            "schema": RECORD_SCHEMA,
            "runner": runner_id,
            "build_key": build_key,
            "provider": provider,
            "host_dir": folder,
            "exe": host_exe,
            "exe_name": os.path.basename(host_exe),
            "exe_sha256": expected,
            "d3d12": d3d12,
            "copied_utc": winutil.utc_iso(),
            "files": count,
            "bytes": size,
            "starts": 0,
        }
        _write_record(folder, record)
    result = dict(record)
    result["copied_now"] = not current
    result["host_dir"] = folder         # the record of a library that was moved names the old place
    result["exe"] = host_exe
    result["version"] = build.get("label") or build_key
    result["source_commit"] = (build.get("source") or {}).get("commit")
    result["build"] = build
    result["cache_dir"] = library.cache_dir(cfg, runner_id)
    result.update(shared_runtime_paths(cfg))
    result["shader_replace_dir"] = _shader_replace_dir(result["host_dir"])
    return result


# ---------------------------------------------------------------- runners of an old configuration file

def source_version(source_dir):
    """(version, commit) of a source checkout from git, each None when unknown.
    Read-only; the checkout is named on the command line so that git's
    ownership check does not refuse a folder of another account."""
    if not source_dir or not os.path.isdir(source_dir):
        return None, None

    def git(*arguments):
        try:
            done = subprocess.run(
                ["git", "-c", "safe.directory=*", "-C", source_dir] + list(arguments),
                capture_output=True, timeout=20, stdin=subprocess.DEVNULL,
                creationflags=winutil.CREATE_NO_WINDOW)
        except (OSError, subprocess.SubprocessError):
            return None
        text = done.stdout.decode("utf-8", "replace").strip()
        return text if done.returncode == 0 and text else None

    return git("describe", "--tags", "--always"), git("rev-parse", "--short", "HEAD")


def _sources(cfg, runner):
    """What a host is made of: [(source path, name inside the host)], existing items only."""
    entry = config.runner_config(cfg, runner)
    exe = entry["exe"]
    if not os.path.isfile(exe):
        raise HostError("the installed %s exe is missing: %s" % (runner, exe))
    exe_dir = os.path.dirname(exe)
    items = [(exe, os.path.basename(exe))]
    for name in runners.HOST_ITEMS:
        source = os.path.join(exe_dir, name)
        if os.path.exists(source):
            items.append((source, name))
    replace = entry.get("shader_replace")
    if replace:
        if not os.path.isdir(replace):
            raise HostError("runners.%s.shader_replace is not a folder: %s" % (runner, replace))
        items.append((replace, SHADER_REPLACE))
    return items


def _configured_status(cfg, runner, provider):
    folder = host_dir(cfg, runner, provider)
    result = {"state": "missing", "detail": "", "host_dir": folder, "record": None, "starts": 0}
    try:
        exe = config.runner_config(cfg, runner)["exe"]
    except config.ConfigError as error:
        result.update(state="no-source", detail=str(error))
        return result
    if not os.path.isfile(exe):
        result.update(state="no-source", detail="the installed exe is missing: %s" % exe)
        return result
    record = read_record(folder)
    host_exe = os.path.join(folder, os.path.basename(exe))
    if record is None or not os.path.isfile(host_exe):
        result["detail"] = "no host in %s (run: bench.py setup)" % folder
        return result
    result["record"] = record
    result["starts"] = start_count(record)
    installed = sha256_file(exe)
    if record.get("exe_sha256") != installed:
        result.update(state="stale", detail="the installed exe has changed since the copy of %s"
                      % events.utc_words(record.get("copied_utc", "?")))
    elif sha256_file(host_exe) != installed:
        result.update(state="stale", detail="the host's exe differs from its record")
    else:
        result.update(state="current", detail="copy of %s" % events.utc_words(record.get("copied_utc", "?")))
    return result


def _configured_sync(cfg, runner, provider, force):
    if runner not in runners.SOURCE_RUNNERS:
        raise HostError("%r is not a source runner" % runner)
    if provider not in runners.PROVIDERS:
        raise HostError("unknown provider %r" % provider)
    provider = host_provider(provider)      # from here on the folder's owner: the record names it
    hosts_root = config.hosts_dir(cfg)
    folder = host_dir(cfg, runner, provider)
    items = _sources(cfg, runner)
    exe = items[0][0]
    installed = sha256_file(exe)
    record = read_record(folder)
    host_exe = os.path.join(folder, os.path.basename(exe))
    current = (not force and record is not None and record.get("exe_sha256") == installed
               and os.path.isfile(host_exe) and sha256_file(host_exe) == installed)
    if not current:
        os.makedirs(hosts_root, exist_ok=True)
        _remove_tree(folder, hosts_root)
        os.makedirs(folder)
        for source, name in items:
            target = os.path.join(folder, name)
            if os.path.isdir(source):
                shutil.copytree(source, target)
            else:
                shutil.copy2(source, target)
        count, size = _folder_size(folder)
        if sha256_file(host_exe) != installed:
            raise HostError("the copied exe does not match the installed one: %s" % host_exe)
        record = {
            "schema": RECORD_SCHEMA,
            "runner": runner,
            "provider": provider,
            "host_dir": folder,
            "exe": host_exe,
            "exe_name": os.path.basename(exe),
            "exe_sha256": installed,
            "source_exe": exe,
            "sources": {name: source for source, name in items},
            "copied_utc": winutil.utc_iso(),
            "files": count,
            "bytes": size,
            "starts": 0,
        }
        _write_record(folder, record)
    result = dict(record)
    result["copied_now"] = not current
    version, commit = source_version(config.runner_config(cfg, runner).get("source_dir"))
    result["version"] = version
    result["source_commit"] = commit
    result["shader_replace_dir"] = _shader_replace_dir(folder)
    return result


# ---------------------------------------------------------------- the interface (design 7.3.5)

def host_status(cfg, runner_id, build_key, provider=None):
    """State of a host without changing anything:
    {"state": "current" | "stale" | "missing" | "no-source", "detail", "host_dir", "record", "starts"}. starts counts
    the runs that started the runner from this copy. host_status(cfg, name, provider) for a runner of an old
    configuration file."""
    if _is_configured_call(build_key, provider):
        return _configured_status(cfg, runner_id, build_key)
    return _library_status(cfg, runner_id, build_key, provider)


def sync_host(cfg, runner_id, build_key, provider=None, force=False):
    """Make the host of a library build and provider an exact copy of the build's payload (plus the shared
    D3D12 runtime when the payload has none) and return its record, with copied_now, version (the build's label),
    source_commit, build, cache_dir, dlss_dir, streamline_dir and shader_replace_dir (None: this build has no such
    folder). Copies only when there is no host yet, when the
    program or the D3D12 runtime in it changed, or when force is set. Never writes outside the runner's hosts
    folder. sync_host(cfg, name, provider, force=...) for a runner of an old configuration file."""
    if _is_configured_call(build_key, provider):
        return _configured_sync(cfg, runner_id, build_key, force)
    if provider is None:
        raise HostError("no provider given for build %s of %s" % (build_key, runner_id))
    return _library_sync(cfg, runner_id, build_key, provider, force)
