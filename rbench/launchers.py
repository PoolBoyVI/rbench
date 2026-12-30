# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""A runner's own launcher, for "Open launcher" on the runner's card.

Many projects publish a launcher beside their runner: a program with a window that sets the runner up, keeps its
settings, updates and starts it. rbench starts it as a double-click in Explorer does, only when the user presses the
button. It gives it no option and no save, does not watch it and never ends it.

    <play folder>\<runner id>\launcher\      (paths.play_dir)
        launcher.json        which launcher the runner has:
                             a copy of rbench's: {"schema": "rbench-launcher-1", "kind": "release", "folder": "1",
                             "program": "alder-win64/alder-launcher.exe", "repo", "tag", "asset", "taken_utc"}, or
                             the user's own, which is started where it is: {..., "kind": "chosen", "program":
                             "D:\\src\\alder\\alder-launcher.exe", "taken_utc"}
        1\  2\ ...           rbench's copies: the whole release, unpacked once more, or the launcher's one file
        new\                 work in progress, emptied before each use

A launcher changes files beside itself. So it never runs in the library, where a build must stay what was measured.
Its folder holds its settings, game files it put there, and the saves of a game that was started from it: rbench moves
it to the Recycle Bin when another one takes its place and the user was told so, and leaves it where it is when a save
or the game file that rbench uses is in it.

What the page gets (api.py, POST /api/runners/<id>/launcher) names no folder of the PC. Errors are LauncherError, a
sentence without a path. Standard library only.
"""
import contextlib
import ctypes
import os
import re
import threading
import zipfile

from . import (elevate, fetch, fileio, firstrun, forge, github, inspect_exe, library, paths, playthrough, save,
               savefinder, source_build, tasks, unpack, winutil)

SCHEMA = "rbench-launcher-1"
RECORD = "launcher.json"
NEW = "new"
COPY, CHOSEN = "release", "chosen"          # the kinds of a record
WORK = "making a launcher ready"            # library.activity
SPARE_BYTES = 200 * 1000 * 1000             # so much stays free on the drive
YOUNG_S = 30                                # a program without a window that is younger than this is still starting
_NUMBER = re.compile(r"^[1-9][0-9]{0,5}$")
_SAVE = re.compile(r"(?i)[\\/]7952987A(?:[\\/]saves([\\/].+)?)?$")          # group 1: something in saves\
_starting = threading.Lock()                # held while Windows is asked to start one: it may be asking the user

NO_PROGRAM = "%s is not a program that this PC can start."
GONE = "%s was gone as soon as it was %s. A virus scanner may have removed it; what it found stands in its own window."
_VIRUS = ("Windows' virus protection stopped %s. rbench changes nothing there; what Windows found is in Windows "
          "Security.")
# What Windows' error numbers say to the user. Another one is told in Windows' own words.
START_ERRORS = {
    5: "Windows did not let %s start. A virus scanner or a rule of this PC can be the reason.",
    225: _VIRUS, 226: _VIRUS,
    740: "%s asks for administrator rights, and rbench does not pass on its own. Start rbench the normal way, or start "
         "the launcher from its folder: More, Launcher, Open folder."}


class LauncherError(library.LibraryError):
    """What cannot be done with a launcher, as a sentence without a path. code: the API's error code."""

    def __init__(self, message, code="refused"):
        super().__init__(message)
        self.code = code


@contextlib.contextmanager
def plain_errors():
    """A file or folder that Windows does not give out, as a LauncherError: the error's own text has the path."""
    try:
        yield
    except OSError as error:
        raise LauncherError("Windows did not let rbench use the launcher's files: %s" % (
            error.strerror or "it gave no reason")) from error


# ---------------------------------------------------------------- which launcher a runner has

def _folder(cfg, runner, *below):
    return os.path.join(paths.play_dir(cfg), library.check_runner_id(runner), "launcher", *below)


def _readable(text):
    """Whether a name can be sent to the page: Windows takes names that are no text."""
    return text == text.encode("utf-8", "replace").decode("utf-8")


def _read(cfg, runner):
    """The record of a runner's launcher; {} when there is none, or none that rbench wrote."""
    record = playthrough._read_json(_folder(cfg, runner, RECORD))
    kind, program, number = (record.get(key) for key in ("kind", "program", "folder"))
    good = record.get("schema") == SCHEMA and isinstance(program, str) and _readable(
        "%s %s" % (program, record.get("tag"))) and (
        kind == CHOSEN and os.path.isabs(program)
        or kind == COPY and isinstance(number, str) and _NUMBER.match(number) and not unpack.entry_problem(program))
    return record if good else {}


def _write(cfg, runner, kind, program, **more):
    playthrough._write_json(_folder(cfg, runner, RECORD), dict(
        {"schema": SCHEMA, "kind": kind, "program": program}, **more, taken_utc=winutil.utc_iso()))


def known(cfg, runner):
    """The launcher of a runner, or None: {"name", "tag", "copy": whether it is rbench's, "number" and "folder" of the
    copy, "path", "there": whether the program is}. A copy whose program is gone has another launcher that lies in its
    place (_renamed) from now on."""
    record = _read(cfg, runner)
    if not record:
        return None
    number = record["folder"] if record["kind"] == COPY else None
    folder = number and _folder(cfg, runner, number)
    path = os.path.join(folder, *unpack._parts(record["program"])) if folder else record["program"]
    there = os.path.isfile(path)
    renamed = _renamed(path) if folder and not there else None
    if renamed:
        path, there = renamed, True
        with contextlib.suppress(OSError):                  # else it is found again the next time
            _write(cfg, runner, COPY, os.path.relpath(path, folder).replace("\\", "/"), folder=number,
                   **{key: record.get(key) for key in ("repo", "tag", "asset")})
    return {"name": os.path.basename(path), "tag": record.get("tag"), "copy": folder is not None, "number": number,
            "folder": folder, "path": path, "there": there}


def _renamed(path):
    """The one launcher that lies where another one is gone: some change their file name when they update. Its name must
    say that it is one, because it starts without a question: a virus scanner may have taken the launcher away and left
    a tool or an installer of its folder. None when there is none, or more than one."""
    found = []
    with contextlib.suppress(OSError), os.scandir(os.path.dirname(path)) as entries:
        for entry in entries:
            if entry.name.lower().endswith(".exe") and inspect_exe.names_launcher(entry.name) and _readable(
                    entry.name) and entry.is_file(follow_symlinks=False):
                with open(entry.path, "rb") as handle:
                    if inspect_exe.may_be_launcher(handle.read(inspect_exe.MAX_BYTES), entry.name):
                        found.append(entry.path)
    return found[0] if len(found) == 1 else None


def public(cfg, runner):
    """What the runner's card knows of its launcher: {"name", "tag", "copy": whether rbench has a copy, this one or an
    older one} or None. The program is not asked for: it may lie on a network drive that is off."""
    try:
        record = _read(cfg, runner)
        return {"name": re.split(r"[\\/]", record["program"])[-1], "tag": record.get("tag"),
                "copy": bool(copies(cfg, runner))} if record else None
    except OSError:
        return None


def copies(cfg, runner):
    """[(number, folder)] of rbench's copies of a runner's launcher."""
    base = _folder(cfg, runner)
    return [(name, os.path.join(base, name)) for name in playthrough._names(base)
            if _NUMBER.match(name) and os.path.isdir(os.path.join(base, name))]


def folders(cfg):
    """([(runner id, folder)] of every copy, also of runners that were removed, [(runner id, program)] of the launchers
    that the user chose). None of these programs is asked for: one may lie on a drive that is off."""
    own, chosen, runners = [], [], []
    with contextlib.suppress(OSError):
        runners = [name for name in playthrough._names(paths.play_dir(cfg)) if library.RUNNER_ID.match(name)]
    for runner in runners:
        with contextlib.suppress(OSError):              # one that cannot be read hides no other
            own += [(runner, folder) for _number, folder in copies(cfg, runner)]
            record = _read(cfg, runner)
            if record.get("kind") == CHOSEN:
                chosen.append((runner, record["program"]))
    return own, chosen


def _below(folder):
    """Everything below a folder, as os.DirEntry, but nothing behind a link or a junction. Raises OSError."""
    stack = [folder]
    while stack:
        with os.scandir(stack.pop()) as entries:
            for entry in entries:
                yield entry
                if entry.is_dir(follow_symlinks=False) and not entry.is_junction():
                    stack.append(entry.path)


def _has_save(folder):
    """Whether a save of the game may be below a folder: a file in 7952987A\\saves, or a link in the place of one of
    the two. Also when the folder cannot be read: nobody knows then."""
    try:
        for entry in _below(folder):
            found = _SAVE.search(entry.path[len(folder):])
            if found and (entry.is_symlink() or entry.is_junction()
                          or found.group(1) and not entry.is_dir(follow_symlinks=False)):
                return True
    except OSError:
        return True
    return False


def _holds(cfg, folder):
    """What is in rbench's copy of a launcher that keeps it where it is: "save", "game" (the game file that rbench uses:
    some launchers unpack the game beside them), or None."""
    if _has_save(folder):
        return "save"
    game = cfg.get("game_exe")
    return "game" if game and any(key.startswith(_inside(folder)) for key in _keys(game)) else None


def _goes(cfg, runner, keep=None):
    """What goes to the Recycle Bin when the runner gets another launcher: {"copy": whether its launcher now is one of
    rbench's copies, which stays only when something is in it (_holds), "older": whether a copy that stayed before goes,
    because nothing is in it any more}. keep: the number of the copy that is the launcher then."""
    record = _read(cfg, runner)
    own = record["folder"] if record.get("kind") == COPY else None
    there = dict(copies(cfg, runner))
    return {"copy": own in there and own != keep,
            "older": any(number not in (own, keep) and not _holds(cfg, folder) for number, folder in there.items())}


def _refuse_untold(cfg, runner, told, keep=None):
    """told: which of _goes() the page spoke of. It knew of less when another window has made a launcher ready since, or
    when what kept an older one was moved out of it."""
    goes = _goes(cfg, runner, keep)
    if goes["copy"] and "copy" not in told:
        raise LauncherError("This runner has got a launcher since you were asked. Press Open launcher to start it.")
    if goes["older"] and "older" not in told:
        raise LauncherError("What is in the folder of an older launcher has changed since you were asked. Press %s."
                            % _again(cfg, runner))


def _again(cfg, runner):
    """What the user presses to be asked again: with a launcher that is there "Open launcher" starts it."""
    it = known(cfg, runner)
    return "\"Launcher\" under \"More\", then \"Use another\"" if it and it["there"] else "Open launcher again"


# ---------------------------------------------------------------- what is open now

def _processes():
    """[(process id, full path)] of the programs that run now, as far as Windows tells."""
    try:
        found = winutil.list_processes()
    except OSError:
        return []
    return [(process["pid"], image) for process in found for image in [winutil.process_image(process["pid"])] if image]


def _keys(path):
    """A path as it is compared, and that of what a link on the way leads to: Windows names a program by that one."""
    return {os.path.normcase(os.path.abspath(path)), os.path.normcase(os.path.realpath(path))}


def _inside(folder):
    """What the path of a program begins with that runs from a folder, for str.startswith."""
    return tuple(key + os.sep for key in _keys(folder))


def _is_program(image, path):
    # The name comes first: only when it runs, the program is asked where a link leads.
    return os.path.basename(image).lower() == os.path.basename(path).lower() and os.path.normcase(image) in _keys(path)


def running(cfg, runner=None, chosen=True):
    """[{"pid", "name", "runner"}] of the programs that run from rbench's copies: launchers, and games they started.
    With chosen also the launchers that the user chose, each by itself: what else runs from its folder, which may be
    Downloads, has nothing to do with it. runner: only this one's."""
    if cfg.get("fake"):
        return []
    own, picked = ([(who, path) for who, path in some if runner in (None, who)] for some in folders(cfg))
    own, picked, found = [(who, _inside(folder)) for who, folder in own], picked if chosen else [], []
    for pid, image in _processes() if own or picked else ():
        whose = [who for who, start in own if os.path.normcase(image).startswith(start)] + [
            who for who, path in picked if _is_program(image, path)]
        if whose:
            found.append({"pid": pid, "name": os.path.basename(image), "runner": whose[0]})
    return found


def name_of(cfg, runner):
    """The name of a runner, also of one that was removed."""
    try:
        return library.get_runner(cfg, runner).get("display_name") or runner
    except library.LibraryError:
        return library.removed_runners(cfg).get(runner, {}).get("name") or runner


def refuse_while_open(cfg, runner):
    """Before a runner's launcher is removed."""
    if WORK in library.activities():
        raise LauncherError("rbench is making a launcher ready. Try again when that is done.", "busy")
    if running(cfg, runner, chosen=False):
        raise LauncherError("The launcher of %s, or a game from its folder, is still open. Close it first."
                            % name_of(cfg, runner), "busy")


# ---------------------------------------------------------------- looking for one

def look(cfg, runner, opening=False):
    """What the page asks the user with: {"offer", "why", "detail", "tag", "gone", "renamed", "copy", "older" (_goes)}.
    opening: this is the press on "Open launcher". When rbench's copy is there without its program, nothing else is
    offered then: one press would take its settings away."""
    it = known(cfg, runner)
    gone = it["name"] if it and not it["there"] else None
    renamed = bool(opening and gone and it["copy"] and os.path.isdir(it["folder"]))
    found = {"offer": None, "why": "none", "detail": None, "tag": it["tag"]} if renamed else _search(cfg, runner)[0]
    return dict(found, gone=gone, renamed=renamed, **_goes(cfg, runner))


def _search(cfg, runner):
    """({"offer", "why", "detail", "tag"}, what take() needs for the offer: (the zip, its build) or (the release,
    {name: its file}, the repository)). First the zip that the runner's build came in, which rbench keeps; when that
    has none, the files of the project's releases, for one request."""
    builds, default = library.list_builds(cfg, runner), library.default_build(cfg, runner)
    build = library._newest_release_build([one for one in builds if one["key"] == default]) \
        or library._newest_release_build(builds)
    source = build["source"] if build else library.get_runner(cfg, runner).get("source") or {}
    tag, repo = source.get("tag"), source.get("repo")
    archive = library._cached_download(cfg, source.get("asset_sha256")) if build else None

    def answer(offer, why, detail=None, tag=tag):
        return {"offer": offer, "why": why, "detail": detail, "tag": tag}

    offer = _in_zip(archive, build) if archive else None
    if offer:
        return answer(offer, "found"), (archive, build)
    try:
        offer, needs = _as_file(cfg, repo, tag) if repo else (None, None)
    except (github.GitHubError, fetch.FetchError, ValueError) as error:
        return answer(None, "site", str(error).rstrip(".")), None
    if offer:
        return answer(offer, "found", tag=offer["tag"]), needs
    if build:
        return answer(None, "none" if archive else "no-zip"), None
    return answer(None, "source" if repo else "unknown"), None      # no build of it is from a release


def _in_zip(archive, build):
    """The offer of the programs in a kept zip that may be its launcher, or None."""
    programs = []
    try:
        with unpack._open(archive) as zipped:
            total = unpack.check_entries(zipped.infolist())
            for info in zipped.infolist():
                path = "/".join(unpack._parts(info.filename))
                name = path.rsplit("/", 1)[-1]
                if not info.filename.lower().endswith(".exe") or info.file_size > inspect_exe.MAX_BYTES:
                    continue
                with zipped.open(info) as handle:
                    data = handle.read(inspect_exe.HEAD_BYTES)
                    if inspect_exe.program_kind(data) != "gui":         # most: a runner is a console program
                        continue
                    data += handle.read()
                if inspect_exe.may_be_launcher(data, name):
                    programs.append({"program": path, "name": name, "bytes": info.file_size,
                                     "named": inspect_exe.names_launcher(name)})
    except (unpack.ArchiveError, zipfile.BadZipFile):
        return None
    programs.sort(key=lambda item: (not item["named"], item["program"].count("/"), item["program"]))
    return {"kind": "zip", "tag": build["source"].get("tag"), "programs": programs, "bytes": total, "hosts": None,
            "checked": True, "sized": True, "take": {"build": build["key"]}} if programs else None


def _as_file(cfg, repo, tag):
    """(the offer, what take() needs) of a release that has the launcher as a file of its own: the build's release
    (tag), else the newest stable one, because some projects publish the launcher in releases of its own. (None, None)
    when there is none."""
    fake = cfg.get("fake")
    releases = _made_up(repo) if fake else github.releases(repo, include_pre=True)
    releases.sort(key=lambda release: release["tag"] != tag)            # the newest first, but this one before all
    for release in releases:
        files = {} if release["prerelease"] and release["tag"] != tag else _launcher_files(release)
        if files:
            break
    else:
        return None, None
    hosts = None
    if github.host_of(repo):
        hosts = [host for asset in files.values() for host in (
            [github.host_of(repo), "files.example.net"] if fake else github.site(repo).file_hosts(release, asset))]
    return {"kind": "file", "tag": release["tag"], "bytes": None, "hosts": hosts and list(dict.fromkeys(hosts)),
            "programs": [{"program": name, "name": name, "bytes": asset.get("size"), "named": True}
                         for name, asset in files.items()],
            "checked": all(github.checksum_sources(release, asset) for asset in files.values()),
            "sized": all(asset.get("size") for asset in files.values()), "take": {"tag": release["tag"]}
            }, (release, files, repo)


def _launcher_files(release):
    """{name: file} of a release's files that are a launcher by their name. One that is published under two names
    counts once, by the shorter one."""
    found = {}
    for asset in sorted(release["assets"], key=lambda asset: (len(asset["name"]), asset["name"])):
        name = asset["name"]
        if name.lower().endswith(".exe") and inspect_exe.names_launcher(name) and asset.get("state") in (
                None, "uploaded") and not github._EXCLUDE.search(name) and not inspect_exe.installer(b"", name) \
                and not unpack.entry_problem(name) and len(unpack._parts(name)) == 1:
            found.setdefault(asset.get("sha256") or asset.get("size") or name, asset)
    return {asset["name"]: asset for asset in found.values()}


def _made_up(repo):
    """The releases that practice mode has instead of a site's."""
    return [{"tag": "v1.2.0", "prerelease": False, "assets": [{
        "name": "%s-launcher.exe" % (library.slug(github.name_of(repo)) or "runner"), "size": 22400000,
        "digest": None if github.host_of(repo) else "sha256:" + "0" * 64}]}]


# ---------------------------------------------------------------- making one ready

def take(cfg, runner, program, source, hosts=None, told=(), progress=None, cancel=None):
    """Make the launcher that the user agreed to this runner's: program and source are "program" and "take" of an offer
    of look(), hosts the hosts it named, told what it said that goes (_refuse_untold). Returns the program's file name.
    A cancelled or failed one leaves nothing."""
    with library.activity(WORK):
        _refuse_untold(cfg, runner, told)
        library._report(progress, line="looking for the launcher")
        found, needs = _search(cfg, runner)                 # the page's word is not enough
        offer = found["offer"] or {"take": None}
        chosen = next((item for item in offer["programs"] if item["program"] == program), None) \
            if offer["take"] == source else None
        if chosen is None:
            raise LauncherError("rbench could not look for the launcher again: %s." % found["detail"] if found["detail"]
                                else "What rbench found has changed since. Press %s." % _again(cfg, runner))
        play, name = paths.play_dir(cfg), chosen["name"]
        if paths.check_path(play):                          # as runone.refuse_play: the runner would not start either
            raise LauncherError("%s. Step 1 of the setup offers a folder that works" % paths.rule_sentence(play))
        _refuse_without_room(play, offer["bytes"] or chosen["bytes"] or 0)
        if cfg.get("fake") and offer["kind"] == "file":
            tasks.simulated("the download of %s" % name, total_bytes=chosen["bytes"])(progress, cancel)
            return name
        with playthrough._unfinished(_folder(cfg, runner, NEW)) as new:
            if offer["kind"] == "zip":
                archive, build = needs
                repo, asset = (build["source"].get(key) for key in ("repo", "asset"))
                library._report(progress, line="unpacking %s" % asset)
                _unpack(archive, new, progress, cancel)
            else:
                release, files, repo = needs
                asset = name
                _download(github.site(repo), release, files[name], new, hosts, offer["checked"],
                          lambda: _again(cfg, runner), progress, cancel)
            path = os.path.join(new, *unpack._parts(program))
            if not os.path.isfile(path):
                raise LauncherError(GONE % (name, "unpacked" if offer["kind"] == "zip" else "downloaded"))
            _mark_as_downloaded(path)
            number = str(max([int(there) for there, _folder_of in copies(cfg, runner)], default=0) + 1)
            fileio.replace(new, _folder(cfg, runner, number))
        try:
            _write(cfg, runner, COPY, program, folder=number, repo=repo, tag=offer["tag"], asset=asset)
        except OSError:
            save._remove_tree(_folder(cfg, runner, number))
            raise
        _tidy(cfg, runner, number)
        return name


def _refuse_without_room(folder, needs):
    free, drive = source_build._free_bytes(folder), os.path.splitdrive(os.path.abspath(folder))[0]
    if free is not None and free < needs + SPARE_BYTES:
        raise LauncherError("There is not enough room for the launcher on drive %s: it needs %d MB and some to spare, "
                            "and %d MB are free." % (drive.rstrip(":") or os.sep, round(needs / 1e6), free // 10**6))


def _unpack(archive, folder, progress, cancel):
    try:
        unpack.safe_extract(archive, folder, cancel=cancel, progress=progress)
    except unpack.ArchiveError as error:
        if isinstance(error.__context__, OSError):          # a full disk, say: its own sentence has the path
            raise error.__context__ from None
        raise LauncherError("the release's zip was refused: %s" % error) from None


def _download(site, release, asset, folder, hosts, checked, again, progress, cancel):
    """Download a launcher that is a file of its own into folder, under its published name. checked: the page said that
    it is checked against a SHA-256, so without one it is refused (forge.py does that by itself). again: _again()."""
    name = asset["name"]
    try:
        allowed = site.download_hosts(release, asset, hosts)
        found = site.expected_sha256(release, asset, cancel, allowed)
        expected = found["sha256"]
        if checked and not expected:
            raise LauncherError("%s. So %s could not be checked, and it was not downloaded. %s" % (
                "; ".join(found["problems"]).rstrip("."), name, "Try again later." if found["unread"] else
                "If you trust it, download it with your browser. Then press %s, and \"Use the one I have\"." % again()))
        library._report(progress, line="downloading %s" % name, bytes=0, total=asset.get("size"))
        path = site.download(release, asset, folder, expected, allowed, progress, cancel)["path"]
    except forge.HostsNeeded as error:
        # A refusal and no question: the page would take the task's question for that of an update.
        new = [host for host in error.question["hosts"] if host not in (hosts or ())] or error.question["hosts"]
        raise LauncherError("%s comes from %s now, which you were not asked about. Nothing was downloaded. Press %s: "
                            "rbench then names it." % (name, forge.in_words(new), again())) from None
    try:
        with open(path, "rb") as handle:
            data = handle.read(inspect_exe.MAX_BYTES)
        if inspect_exe.program_kind(data) is None:
            raise LauncherError("What came as %s is not a Windows program, so nothing was kept. Try again later."
                                % name)
        if inspect_exe.installer(data, name):
            raise LauncherError("%s looks like an installer, and rbench starts none. It was not kept." % name)
        fileio.replace(path, os.path.join(folder, name))
    except FileNotFoundError:
        raise LauncherError(GONE % (name, "downloaded")) from None


def _mark_as_downloaded(path):
    """Tell Windows that the program came from the internet, as a browser does: it may then ask before the first start.
    A drive that cannot keep the mark is no reason to stop."""
    if os.name == "nt":
        with contextlib.suppress(OSError), open(path + ":Zone.Identifier", "w", encoding="ascii") as handle:
            handle.write("[ZoneTransfer]\nZoneId=3\n")


def choose(cfg, runner, path, told=()):
    """Make a program of the user's this runner's launcher. It stays where it is. Any program that this PC can start
    is taken, but no installer: some projects have one program for both, the launcher and the game. told: as in take."""
    path = os.path.abspath(path)
    name = os.path.basename(path).encode("utf-8", "replace").decode("utf-8")
    number, folder = next(((number, folder) for number, folder in copies(cfg, runner)
                           if winutil.path_is_under(path, folder)), (None, None))
    if number is None and savefinder._inside(path, savefinder._own_folders(cfg)):
        raise LauncherError("This is one of rbench's own files, which nothing else may use. Choose the launcher in the "
                            "folder where you installed the runner.")
    with open(path, "rb") as handle:
        data = handle.read(inspect_exe.MAX_BYTES)
    if not name.lower().endswith(".exe") or not _readable(path) or inspect_exe.program_kind(data) is None:
        raise LauncherError(NO_PROGRAM % name)
    if inspect_exe.installer(data, name, described=False):
        raise LauncherError("%s looks like an installer or updater, and rbench starts none. Run it yourself, then "
                            "choose the launcher that it puts on this PC." % name)
    _refuse_untold(cfg, runner, told, number)
    if number is None:
        _write(cfg, runner, CHOSEN, path)
    else:
        before = _read(cfg, runner)
        _write(cfg, runner, COPY, os.path.relpath(path, folder).replace("\\", "/"), folder=number, **{
            key: before.get(key) if before.get("folder") == number else None for key in ("repo", "tag", "asset")})
    _tidy(cfg, runner, number)


def start_folder(cfg, runner):
    """Where Windows' dialog opens for choose(): where the launcher is or was, else where the runner was picked. None
    when neither is there; a drive that is off is not waited for."""
    it = known(cfg, runner)
    original = (library.get_runner(cfg, runner).get("source") or {}).get("original_path")
    places = [os.path.dirname(it["path"]), it["folder"]] if it else []
    places = [place for place in places + [original and os.path.dirname(original)] if place]
    return next(iter(savefinder._there(places)), None)


# ---------------------------------------------------------------- the button, and More, Launcher

def start(cfg, runner, owner_hwnd=None):
    """Open the runner's launcher: {"opened": its file name, "again": whether it was open already}. None when none is
    known or its program is gone. Practice mode starts nothing and says so ("simulated")."""
    if not _starting.acquire(blocking=False):
        raise LauncherError("rbench is starting a launcher already: answer Windows' question, or wait a moment.",
                            "busy")
    try:
        it = known(cfg, runner)
        if it is None or not it["there"]:
            return None
        name = it["name"]
        if cfg.get("fake"):
            return {"opened": name, "simulated": True}
        if _open_already(it["path"]):
            return {"opened": name, "again": True}
        try:
            elevate.open_program(it["path"], owner_hwnd)
        except elevate.ElevationDeclined:
            raise LauncherError("Windows did not start %s, because its question was answered with no. Press Open "
                                "launcher to try again." % name, "elevation_declined") from None
        except OSError as error:                            # errno: Windows' own number
            if error.errno in (2, 3):                       # gone since it was looked for
                return None
            words = START_ERRORS.get(error.errno)
            raise LauncherError(words % name if words else "Windows could not start %s: %s" % (
                name, ctypes.FormatError(error.errno or 0).strip())) from None
        return {"opened": name, "again": False}
    finally:
        _starting.release()


def _open_already(path):
    """Whether the program runs and need not be started again: its window comes to the front, or it was started a moment
    ago and has none yet. One that has had none for longer may sit beside the clock; started again, it shows itself."""
    pids = [pid for pid, image in _processes() if _is_program(image, path)]
    for pid in pids:
        window = winutil.find_main_window(pid)
        if window:
            winutil.bring_back(window)
            return True
    begun = [winutil.process_start_time(pid) for pid in pids]
    return any((winutil.utc_now() - winutil.filetime_to_datetime(moment)).total_seconds() < YOUNG_S
               for moment in begun if moment is not None)


def _known(cfg, runner):
    it = known(cfg, runner)
    if it is None:
        raise LauncherError("rbench does not know of a launcher for %s." % name_of(cfg, runner), "not_found")
    return it


def info(cfg, runner):
    """{"name", "tag", "copy", "bytes": what rbench's copy takes now, "holds": what keeps it from the bin (_holds),
    "older": whether an older copy goes there when this launcher is removed (_goes)}."""
    it = _known(cfg, runner)
    return {"name": it["name"], "tag": it["tag"], "copy": it["copy"],
            "bytes": firstrun.folder_bytes(it["folder"]) if it["copy"] else None,
            "holds": _holds(cfg, it["folder"]) if it["copy"] and os.path.isdir(it["folder"]) else None,
            "older": _goes(cfg, runner)["older"]}


def program_folder(cfg, runner):
    """The folder of the launcher's program, for "Open folder"."""
    it = _known(cfg, runner)
    for folder in (os.path.dirname(it["path"]), it["folder"]):
        if folder and os.path.isdir(folder):
            return folder
    raise LauncherError("The folder of this launcher is not there now.", "not_found")


def _tidy(cfg, runner, keep=None):
    """Move the copies of a runner's launcher but one to the Recycle Bin: {number: "save", "game" or "kept"} of those
    that stay, because of what is in them (_holds) or because they cannot be moved now. The next one that is made ready
    tries again."""
    left = {}
    others = [(number, folder) for number, folder in copies(cfg, runner) if number != keep]
    images = [os.path.normcase(image) for _pid, image in _processes()] if others else []
    for number, folder in others:
        start = _inside(folder)
        running = any(image.startswith(start) for image in images)          # it may be about to write a save
        stays = "kept" if running else _holds(cfg, folder)
        if stays is None:
            try:
                library._trash_inside(folder, _folder(cfg, runner))
            except (library.LibraryError, OSError):
                stays = "kept"
        if stays:
            left[number] = stays
    return left


def remove(cfg, runner, forget=True, told=None):
    """Remove a runner's launcher: rbench's copies go to the Recycle Bin, but for one that holds something (_holds); a
    program that the user chose stays where it is. Returns what became of the copy: "gone", "save" or "game" (it stays
    because of that) or "kept" (it could not be moved).
    The runner has no launcher then, unless its copy could not be moved. forget=False, when the runner itself is
    removed: a launcher that is still there is its launcher again when it is added again, and an older copy that stays
    is told too. told: which of _goes() the question spoke of; None when it named what keeps a copy, whichever it is."""
    if told is not None:
        goes, it = _goes(cfg, runner), _read(cfg, runner)
        if goes["older"] and "older" not in told or goes["copy"] and "copy" not in told and not _holds(
                cfg, _folder(cfg, runner, it["folder"])):
            raise LauncherError("This launcher, or what is in its folder, has changed since you were asked. Press "
                                "Remove again.")
    try:
        record, left = _read(cfg, runner), _tidy(cfg, runner)
    except OSError:
        return "kept"
    here = left.get(record["folder"], "gone") if record.get("kind") == COPY else "gone" if record else next(
        iter(left.values()), "gone")
    stays = here == "kept" or not forget
    if stays and record.get("kind") == COPY:
        stays = os.path.isfile(_folder(cfg, runner, record["folder"], *unpack._parts(record["program"])))
    if not stays:
        fetch.remove_quietly(_folder(cfg, runner, RECORD))
    if here == "gone" and not forget:                       # no other launcher will take an older one along
        here = next(iter(left.values()), "gone")
    with contextlib.suppress(OSError):
        save._remove_tree(_folder(cfg, runner, NEW))        # of one that was cut short
        if not os.listdir(_folder(cfg, runner)):            # Windows removes a junction whatever is behind it
            os.rmdir(_folder(cfg, runner))
    return here
