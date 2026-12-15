"""Hosts: the private copy of a runner that a run starts.

The installed runner folders are cargo output folders that a build replaces
at any time, and nothing of ours may be put beside an installed exe. So each
runner is copied to <work_dir>/hosts/<runner>-<provider>, under its own exe
name (the graphics driver keeps a profile per exe name), and the exe's hash
is recorded with every run.
"""
import hashlib
import json
import os
import shutil
import subprocess

from . import config, fileio, runners, winutil

RECORD_NAME = ".rbench-host.json"
RECORD_SCHEMA = "rbench-host-1"
SHADER_REPLACE = "shader-replace"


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


def host_dir(cfg, runner, provider):
    return os.path.join(config.hosts_dir(cfg), "%s-%s" % (runner, provider))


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


def host_status(cfg, runner, provider):
    """State of a host without changing anything:
    {"state": "current" | "stale" | "missing" | "no-source", "detail", "host_dir", "record",
    "starts"}. starts counts the runs that started the runner from this copy."""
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
                      % record.get("copied_utc", "?"))
    elif sha256_file(host_exe) != installed:
        result.update(state="stale", detail="the host's exe differs from its record")
    else:
        result.update(state="current", detail="copy of %s" % record.get("copied_utc", "?"))
    return result


def _remove_tree(folder, hosts_root):
    if not winutil.path_is_under(folder, hosts_root):
        raise HostError("refusing to remove %s: it is not inside %s" % (folder, hosts_root))
    if os.path.isdir(folder):
        shutil.rmtree(folder)


def sync_host(cfg, runner, provider, force=False):
    """Make hosts/<runner>-<provider> an exact copy of the installed runner and
    return its record. Copies only when there is no host yet, when the
    installed exe's hash has changed, or when force is set. Never writes
    outside <work_dir>/hosts."""
    if runner not in runners.SOURCE_RUNNERS:
        raise HostError("%r is not a source runner" % runner)
    if provider not in runners.PROVIDERS:
        raise HostError("unknown provider %r" % provider)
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
        count = size = 0
        for source, name in items:
            target = os.path.join(folder, name)
            if os.path.isdir(source):
                shutil.copytree(source, target)
                for root, _, files in os.walk(target):
                    count += len(files)
                    size += sum(os.path.getsize(os.path.join(root, item)) for item in files)
            else:
                shutil.copy2(source, target)
                count += 1
                size += os.path.getsize(target)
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
    return result
