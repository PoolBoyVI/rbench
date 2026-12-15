"""The data folder of one run: a fresh copy of the benchmark save, and the
game's settings profile container beside it.

Without the container the game shows its first-run setup (terms, brightness
and more), and the harness's accept presses would click through it blindly.
With it the setup does not appear (live tests, continuation notes section 2).
setup copies the container from the user's own data folder into
<work_dir>\\vendor\\profile; runs copy it from there. It is the user's own data:
it never enters the repository.

    <work_dir>\\vendor\\profile\\[7952987A\\saves\\<user>\\<save>\\]SettingsProfileSettings~<id>\\<version>\\...
    <run>\\data\\7952987A\\saves\\<user>\\<save>\\SettingsProfileSettings~<id>\\<version>\\...

The container's hash is the vendor manifest's: SHA-256 over the lines
"<path>\\t<size>\\t<sha256>\\n" of its files, paths relative to the container
folder ("v8/0"), sorted.
"""
import json
import os
import shutil

from . import config, hosts, runners

CONTAINER_PREFIX = "SettingsProfileSettings~"
# Where the benchmark save keeps its containers; used when the copied save
# does not show it by itself.
SAVE_USER_DIR = os.path.join("0009000000000001", "00000000-0000-0000-0000-00007952987a")
_SEARCH_DEPTH = 6


class DataError(Exception):
    pass


def save_source(cfg):
    return os.path.join(config.vendor_dir(cfg), "kelvaroq", "save", runners.TITLE_ID)


def profile_root(cfg):
    return os.path.join(config.vendor_dir(cfg), "profile")


def _find_containers(root):
    found = []
    base_depth = root.rstrip("\\/").count(os.sep)
    for folder, dirs, _ in os.walk(root):
        if folder.count(os.sep) - base_depth >= _SEARCH_DEPTH:
            dirs[:] = []
            continue
        for name in list(dirs):
            if name.startswith(CONTAINER_PREFIX):
                found.append(os.path.join(folder, name))
                dirs.remove(name)
    return sorted(found)


def _container_files(container):
    """{path from the container's name on, with forward slashes: (size, sha256)}."""
    parent = os.path.dirname(container)
    files = {}
    for folder, _, names in os.walk(container):
        for name in names:
            full = os.path.join(folder, name)
            files[os.path.relpath(full, parent).replace("\\", "/")] = (
                os.path.getsize(full), hosts.sha256_file(full))
    return files


def _normalise(relative):
    """A recorded path reduced to the part from the container's name on, or None."""
    text = str(relative).replace("\\", "/")
    at = text.find(CONTAINER_PREFIX)
    return text[at:] if at >= 0 else None


def _recorded_files(cfg):
    """What the vendor manifests say about the container: {normalised path:
    {"size", "sha256"}}. The kelvaroq owner's vendor module records it; its
    exact shape is read loosely: a "profile" section with "files", entries of
    the main "files" under "profile/", or a manifest.json in vendor\\profile."""
    recorded = {}

    def take(files):
        if not isinstance(files, dict):
            return
        for name, entry in files.items():
            key = _normalise(name)
            if key and isinstance(entry, dict):
                recorded[key] = entry

    manifests = []
    try:
        from . import vendor
        manifests.append(vendor.load_manifest(cfg))
    except Exception:
        pass
    try:
        with open(os.path.join(profile_root(cfg), "manifest.json"), "r", encoding="utf-8") as handle:
            manifests.append(json.load(handle))
    except (OSError, ValueError):
        pass
    for manifest in manifests:
        if not isinstance(manifest, dict):
            continue
        section = manifest.get("profile") or manifest.get("profile_container")
        if isinstance(section, dict):
            take(section.get("files"))
        files = manifest.get("files")
        if isinstance(files, dict):
            take({name: entry for name, entry in files.items()
                  if str(name).replace("\\", "/").startswith("profile/")})
    return recorded


def digest(files):
    """The container's hash from {path from the container's name on: (size, sha256)}."""
    return hosts.tree_digest([(path.partition("/")[2], size, sha) for path, (size, sha) in files.items()])


def _below_title(container, root):
    """Where the container belongs below the run's title folder
    ("saves/<user>/<save>/SettingsProfileSettings~..."), when the vendor folder
    keeps it at that place below a title folder; else None."""
    parts = os.path.relpath(container, root).replace("\\", "/").split("/")
    if len(parts) == 5 and parts[1].lower() == "saves":
        return "/".join(parts[1:])
    return None


def find_container(cfg):
    """The settings profile container in the vendor folder:
    {"state": "ok" | "unlisted" | "missing" | "bad", "detail", "dir", "name",
    "container", "versions", "files", "sha256", "manifest_match"}. Reads only."""
    root = profile_root(cfg)
    result = {"state": "missing", "detail": "", "dir": None, "name": None, "container": None, "versions": [],
              "files": 0, "sha256": None, "manifest_match": None}
    containers = _find_containers(root) if os.path.isdir(root) else []
    if not containers:
        result["detail"] = ("no %s* folder in %s (run: bench.py setup; the container comes from the user's own "
                            "data folder, configuration key profile_container)" % (CONTAINER_PREFIX, root))
        return result
    if len(containers) > 1:
        result.update(state="bad", detail="more than one profile container in %s: %s" % (
            root, ", ".join(os.path.basename(path) for path in containers)))
        return result
    container = containers[0]
    versions = sorted(name for name in os.listdir(container) if os.path.isdir(os.path.join(container, name)))
    files = _container_files(container)
    result.update(dir=container, name=os.path.basename(container), versions=versions, files=len(files),
                  container=_below_title(container, root))
    if not versions or not files:
        result.update(state="bad", detail="the profile container %s holds no version folder with files" % container)
        return result
    newest = max(versions, key=lambda name: (len(name), name))
    if not os.path.isfile(os.path.join(container, newest, "manifest")):
        result.update(state="bad", detail="the profile container's newest version %s has no manifest file"
                      % os.path.join(container, newest))
        return result
    result["sha256"] = digest(files)
    recorded = _recorded_files(cfg)
    if not recorded:
        result.update(state="unlisted", detail="%s (%d files) is not listed in a vendor manifest" % (
            container, len(files)))
        return result
    current = {path: {"size": size, "sha256": digest} for path, (size, digest) in files.items()}
    differ = sorted(path for path in set(recorded) | set(current)
                    if path not in recorded or path not in current
                    or recorded[path].get("size") != current[path]["size"]
                    or str(recorded[path].get("sha256", "")).lower() != current[path]["sha256"])
    if differ:
        result.update(state="bad", manifest_match=False,
                      detail="the profile container differs from the vendor manifest: %s (run: bench.py setup)"
                      % ", ".join(differ))
        return result
    result.update(state="ok", manifest_match=True, detail="%s, %s, %d files, as in the vendor manifest" % (
        container, "/".join(versions), len(files)))
    return result


def user_dir(title_dir):
    """The folder of the copied save that holds its containers (saves\\<user>\\<save>)."""
    saves = os.path.join(title_dir, "saves")
    found = []
    if os.path.isdir(saves):
        for first in os.listdir(saves):
            level = os.path.join(saves, first)
            if os.path.isdir(level):
                found += [os.path.join(level, second) for second in os.listdir(level)
                          if os.path.isdir(os.path.join(level, second))]
    return found[0] if len(found) == 1 else os.path.join(saves, SAVE_USER_DIR)


def prepare(cfg, run_dir, fake=False):
    """Make <run>\\data\\7952987A: the benchmark save, then the profile container.

    Returns {"save_sha256", "profile"} for run.json. profile is the container's
    record with "in_place" true, or {"in_place": false, "reason"} when no
    container could be put in place (only a fake run goes on without one;
    preflight refuses a real run first). Raises DataError when the save is
    missing in a real run."""
    data = os.path.join(run_dir, "data")
    title = os.path.join(data, runners.TITLE_ID)
    save_sha256 = None
    if fake and not os.path.isdir(save_source(cfg)):
        os.makedirs(os.path.join(title, "saves"))
    else:
        if not os.path.isdir(save_source(cfg)):
            raise DataError("the benchmark save is missing: %s (run: bench.py setup)" % save_source(cfg))
        shutil.copytree(save_source(cfg), title)
        # Hashed as copied, before the container, the settings file or the game touch the folder;
        # the same method as the vendor manifest's save hash.
        save_sha256 = hosts.tree_sha256(data)
    found = find_container(cfg)
    if found["state"] not in ("ok", "unlisted"):
        return {"save_sha256": save_sha256, "profile": {"in_place": False, "reason": found["detail"]}}
    if found["container"]:
        target = os.path.join(title, found["container"].replace("/", os.sep))
    else:
        target = os.path.join(user_dir(title), found["name"])
    if os.path.exists(target):
        raise DataError("the benchmark save already holds a profile container: %s" % target)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    shutil.copytree(found["dir"], target)
    copied = digest(_container_files(target))
    if copied != found["sha256"]:
        raise DataError("the copied profile container differs from %s" % found["dir"])
    return {"save_sha256": save_sha256, "profile": {
        "in_place": True, "container": os.path.relpath(target, title).replace("\\", "/"),
        "name": found["name"], "versions": found["versions"], "files": found["files"], "sha256": copied,
        "manifest_match": found["manifest_match"], "source": found["dir"]}}
