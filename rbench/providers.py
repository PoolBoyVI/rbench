# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""Providers: the two ways the flight plugin gets into a runner's process.

shvi  ScriptHook VI's core (shvi_core.dll) from rbench's hook pack, started by
      rbench's proxy xinput1_4.dll beside the host exe. The hook folder
      <run>\\shvi is private to the run: the core, its native table and the
      flight plugin, copied from the verified hook pack, plus overlay.off and
      crash_report.off (no drawing, no crash helper).
vise  VISE's proxy and core beside the host exe (installed on demand,
      vendor.install_vise); its bridge loads the same plugin. Its files are
      removed from the host again after the run.

Everything that differs between the two is in this module. The rest of the
harness only knows the plugin's event file.
"""
import json
import os
import re
import shutil

from . import config, hosts, paths, vendor

PLUGIN_NAME = "benchmark_flyover.asi"
PROXY_NAME = "xinput1_4.dll"
STAGED_RECORD = ".rbench-staged.json"
VISE_LOG = "vise.log"
VISE_ROOT_FILES = ("xinput1_4.dll", "vise_core.dll", "vise.ini")
VISE_DEFAULT_STAGED = VISE_ROOT_FILES + ("profiles/1.0.2.1.json", "profiles/natives.1.0.2.1.json",
                                         "plugins/" + PLUGIN_NAME)

_SHVI_READY = re.compile(r"ready: (\d+) plugin")
_SHVI_INERT = ("staying inert", "preflight refused:")
_VISE_READY = ("script-thread inline hook installed at", "loaded plugin '%s'" % PLUGIN_NAME)
# Lines of VISE's log that mean the hook will not fly the plugin,
# or that VISE does something a benchmark run must not have.
_VISE_INERT = (
    "vise.ini not found; using defaults", "problem in 'vise.ini'", "script-thread inline hook skipped",
    "plugins directory unavailable", "no native map entries loaded", "no valid profiles loaded",
    "failed to load profile", "[ERROR]", "DX12 ImGui overlay installed", "save blob installed",
    "attached ViceHook compatibility bridge", "plugin tick faulted", "plugin script fiber faulted",
    "script-context check faulted",
)


class ProviderError(Exception):
    pass


def proxy_build_path():
    """The proxy DLL a run puts beside the host: <install>\\proxy\\xinput1_4.dll in an installed rbench (design 2.5,
    where the image puts it), else <app root>\\proxy\\build\\xinput1_4.dll of a checkout (proxy\\build.cmd)."""
    install = paths.install_root()
    if install is not None:
        return os.path.join(install, "proxy", PROXY_NAME)
    return os.path.join(config.repo_dir(), "proxy", "build", PROXY_NAME)


SHVI_FOLDER = "shvi"
# Marker files the hook reads from its own folder: no overlay (no drawing, no DXGI hooks) and no crash helper.
SHVI_MARKERS = ("overlay.off", "crash_report.off")


def vendor_paths(cfg):
    """Where a run's files come from: the hook pack's three files and VISE's folder."""
    files = vendor.hook_pack_files(cfg)
    return {
        "hook_pack_dir": vendor.hook_pack_dir(cfg),
        "hook_dir": vendor.hook_pack_dir(cfg),
        "hook": files["hook"],
        "natives": files["natives"],
        "plugin": files["plugin"],
        "vise_dir": vendor.vise_dir(cfg),
    }


def check_combination(provider, input_method):
    """A sentence when provider and input method do not go together, else None."""
    if provider not in ("shvi", "vise"):
        return "unknown provider %r" % provider
    if input_method not in ("keys", "script"):
        return "unknown input method %r" % input_method
    if input_method == "keys" and provider != "shvi":
        return ("input method keys needs provider shvi: only our proxy has the virtual controller; "
                "use --input script with provider %s" % provider)
    return None


def hook_log_path(provider, host, run_dir):
    if provider == "shvi":
        return os.path.join(run_dir, "shvi", "shvi.log")
    return os.path.join(host["host_dir"], VISE_LOG)


def _require(path, what, advice="run: bench.py setup"):
    if not os.path.exists(path):
        raise ProviderError("%s is missing: %s (%s)" % (what, path, advice))


def _verified_pack(cfg):
    """verify_hook_pack's result, or ProviderError naming what is wrong with the pack."""
    checked = vendor.verify_hook_pack(cfg)
    if not checked["ok"]:
        raise ProviderError("the hook pack does not verify: %s" % "; ".join(checked["problems"]))
    return checked


def _copy_checked(source, target, sha256):
    os.makedirs(os.path.dirname(target), exist_ok=True)
    shutil.copyfile(source, target)
    if hosts.sha256_file(target) != sha256:
        raise ProviderError("the copy of %s differs from the hook pack's file" % source)


def _copy_if_different(source, target):
    if os.path.isfile(target) and hosts.sha256_file(source) == hosts.sha256_file(target):
        return False
    shutil.copy2(source, target)
    return True


def _stage_shvi(cfg, host, run_dir, input_method):
    root = os.path.join(run_dir, SHVI_FOLDER)
    if os.path.exists(root):
        raise ProviderError("the run already has a hook folder: %s" % root)
    if cfg.get("fake"):
        os.makedirs(os.path.join(root, "plugins"))
    else:
        checked = _verified_pack(cfg)
        _require(proxy_build_path(), "the proxy DLL")
        folder = checked["folder"]
        # Only the three files the hook needs: the core, its native table and the flight plugin (the hook loads
        # every .asi in plugins\, so that folder holds ours alone). Each copy is checked against the pack.
        os.makedirs(root)
        for name in (vendor.HOOK_FILE, vendor.NATIVES_FILE, vendor.PLUGIN_FILE):
            _copy_checked(os.path.join(folder, *name.split("/")), os.path.join(root, *name.split("/")),
                          checked["files"][name]["sha256"])
        _copy_if_different(proxy_build_path(), os.path.join(host["host_dir"], PROXY_NAME))
    for marker in SHVI_MARKERS:
        with open(os.path.join(root, marker), "wb"):
            pass
    env = {
        "RBENCH_PROXY": "1",
        "RBENCH_HOOK_DLL": os.path.join(root, "shvi_core.dll"),
        "RBENCH_PROXY_LOG": os.path.join(run_dir, "proxy.log"),
    }
    if input_method == "keys":
        env["RBENCH_KEYS_FILE"] = os.path.join(run_dir, "keys.txt")
    return {"env": env, "hook_log": os.path.join(root, "shvi.log")}


def _vise_sources(cfg):
    """[(source file, path inside the host with forward slashes)] for a VISE staging:
    VISE's proxy, core, rbench's vise.ini and the two profiles (no Luau plugin, no
    scripts), plus the flight plugin from the hook pack."""
    status = vendor.vise_status(cfg)
    if not status["verified"]:
        raise ProviderError("VISE is not ready: %s (install it from rbench's settings, or use provider shvi)"
                            % "; ".join(status["problems"]))
    root = status["dir"]
    items = [(os.path.join(root, name), name) for name in VISE_ROOT_FILES]
    items += [(os.path.join(root, "profiles", name), "profiles/" + name)
              for name in ("1.0.2.1.json", "natives.1.0.2.1.json")]
    for source, relative in items:
        _require(source, "VISE's " + relative)
    checked = _verified_pack(cfg)
    items.append((os.path.join(checked["folder"], *vendor.PLUGIN_FILE.split("/")), "plugins/" + PLUGIN_NAME))
    return items


def _stage_vise(cfg, host, run_dir):
    folder = host["host_dir"]
    if not os.path.isdir(folder):
        raise ProviderError("the host folder is missing: %s" % folder)
    _unstage_vise(folder, None)
    if not cfg.get("fake"):
        items = _vise_sources(cfg)
        # The record is written first, so that a staging cut short can still be undone.
        _write_staged(folder, [relative for _, relative in items], run_dir)
        for source, relative in items:
            target = os.path.join(folder, relative.replace("/", os.sep))
            os.makedirs(os.path.dirname(target), exist_ok=True)
            shutil.copy2(source, target)
    else:
        _write_staged(folder, [], run_dir)
    return {"env": {}, "hook_log": os.path.join(folder, VISE_LOG)}


def _write_staged(folder, files, run_dir):
    with open(os.path.join(folder, STAGED_RECORD), "w", encoding="utf-8") as handle:
        json.dump({"provider": "vise", "files": files, "run_dir": run_dir}, handle, indent=1)


def _unstage_vise(folder, run_dir):
    """Take VISE's files out of a host again. With a run folder, vise.log is
    first copied there as hook.log. Raises ProviderError naming what could not
    be removed (the files are locked while the runner still runs)."""
    if not os.path.isdir(folder):
        return
    record_path = os.path.join(folder, STAGED_RECORD)
    files = list(VISE_DEFAULT_STAGED)
    try:
        with open(record_path, "r", encoding="utf-8") as handle:
            files += [name for name in json.load(handle).get("files", []) if isinstance(name, str)]
    except (OSError, ValueError, AttributeError):
        pass
    log = os.path.join(folder, VISE_LOG)
    if run_dir and os.path.isfile(log) and os.path.isdir(run_dir):
        shutil.copyfile(log, os.path.join(run_dir, "hook.log"))
    failed = []
    for relative in dict.fromkeys(files + [VISE_LOG]):
        if ".." in relative.replace("\\", "/").split("/") or os.path.isabs(relative):
            continue
        target = os.path.join(folder, relative.replace("/", os.sep))
        try:
            os.remove(target)
        except FileNotFoundError:
            pass
        except OSError as error:
            failed.append("%s (%s)" % (target, error.strerror or error))
    for name in ("profiles", "plugins"):
        try:
            os.rmdir(os.path.join(folder, name))
        except OSError:
            pass
    if failed:
        raise ProviderError("could not remove VISE's files from the host: " + "; ".join(failed))
    try:
        os.remove(record_path)
    except FileNotFoundError:
        pass


def stage(provider, cfg, host, run_dir, input_method):
    """Put the provider's files in place for one run.
    Returns {"env": variables for the runner process, "hook_log": path of the hook's log}."""
    problem = check_combination(provider, input_method)
    if problem:
        raise ProviderError(problem)
    if provider == "shvi":
        return _stage_shvi(cfg, host, run_dir, input_method)
    return _stage_vise(cfg, host, run_dir)


def unstage(provider, cfg, host, run_dir):
    """Undo what stage put beside the host exe. Safe to call more than once.
    shvi leaves nothing to undo: its proxy does nothing without RBENCH_PROXY=1."""
    if provider == "vise":
        _unstage_vise(host["host_dir"], run_dir)


def _host_folders(cfg, problems):
    """Every host folder there is: hosts.host_dirs (WP-E2) when the module has it, else the same rule here: the
    hosts of an old configuration file (<work_dir>\\hosts\\<name>-<provider>) and the library builds' hosts
    (<library>\\runners\\<id>\\hosts\\<key>-<provider>). A library that cannot be read is added to problems."""
    lister = getattr(hosts, "host_dirs", None)
    if lister is not None:
        try:
            return list(lister(cfg))
        except Exception as error:       # another owner's module: report it, clean what can be reached
            problems.append("the host folders could not be listed: %s" % error)
    roots = [config.hosts_dir(cfg)] if (cfg or {}).get("work_dir") else []
    try:
        from . import library
        roots += [library.hosts_dir(cfg, runner_id) for runner_id in library.runner_ids(cfg)]
    except Exception as error:           # an unreadable library must not stop the clean-up of the other hosts
        problems.append("the runner library could not be read: %s" % error)
    found = []
    for root in dict.fromkeys(roots):
        if not os.path.isdir(root):
            continue
        for name in sorted(os.listdir(root)):
            folder = os.path.join(root, name)
            if os.path.isdir(folder) and not os.path.islink(folder):
                found.append(folder)
    return found


def unstage_leftovers(cfg):
    """Emergency clean-up without a run: take VISE's files out of every host folder (library builds' hosts and
    those of an old configuration file) that still has a staging record. Returns the problems as sentences."""
    problems = []
    for folder in _host_folders(cfg, problems):
        record_path = os.path.join(folder, STAGED_RECORD)
        if not os.path.isfile(record_path):
            continue
        run_dir = None
        try:
            with open(record_path, "r", encoding="utf-8") as handle:
                run_dir = json.load(handle).get("run_dir")
        except (OSError, ValueError, AttributeError):
            pass
        try:
            _unstage_vise(folder, run_dir if isinstance(run_dir, str) else None)
        except (ProviderError, OSError) as error:
            problems.append(str(error))
    return problems


def _read_log(path):
    try:
        with open(path, "rb") as handle:
            return handle.read().decode("utf-8", "replace")
    except OSError:
        return ""


def hook_log_tail(hook_log, lines=3):
    """The last lines of the hook's log, for failure messages."""
    text = [line.strip() for line in _read_log(hook_log).splitlines() if line.strip()]
    return " | ".join(text[-lines:])


def hook_state(provider, hook_log):
    """"waiting", "ready" or "inert: <reason>", read from the hook's log.

    shvi is ready at its line "ready: <n> plugin(s); ..." with n of at least 1,
    and inert at any "staying inert" line. vise is ready when its script-thread
    hook is installed and the plugin is loaded, and inert at any of the lines
    _VISE_INERT lists as a failed or unwanted start."""
    text = _read_log(hook_log)
    if not text:
        return "waiting"
    lines = text.splitlines()
    if provider == "shvi":
        for line in lines:
            if any(needle in line for needle in _SHVI_INERT):
                return "inert: " + line.strip()
        match = _SHVI_READY.search(text)
        if match:
            if int(match.group(1)) < 1:
                failed = [line.strip() for line in lines if line.lstrip().startswith("plugin ")
                          or " plugin " in line and ("failed" in line or "skipped" in line
                                                     or "returned" in line)]
                return "inert: the hook loaded no plugin" + (": " + " | ".join(failed[-2:]) if failed else "")
            return "ready"
        return "waiting"
    for line in lines:
        if any(needle in line for needle in _VISE_INERT):
            return "inert: " + line.strip()
    if "plugin directory load complete: loaded=0" in text:
        return "inert: VISE loaded no plugin"
    if all(needle in text for needle in _VISE_READY):
        return "ready"
    return "waiting"
