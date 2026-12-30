# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""The host bridge: native services the page cannot do itself (design 2.3, 7.3.10).

The desktop host (rbench/host_dialogs.py, WP-I) implements HostBridge with the Windows file and folder dialogs,
Explorer, the default browser and the window handle that owns an administrator prompt. The API (api.py) calls only
this interface, so it runs unchanged without a window: NullBridge answers every picker with None (the user
"cancelled") and opens nothing, and tools/dev_server.py has a bridge of its own for a browser.

open_url() may open only addresses on GitHub and the PortWatch Lab's pages (allowed_url); a host checks with it
before it starts the default browser. PURPOSES names what each picker of POST /api/dialog/file and /api/dialog/folder is for: its title
and, for files, its filters.
"""
import os
import sys
import urllib.parse

try:
    from typing import Protocol
except ImportError:                     # pragma: no cover - every supported Python has it
    Protocol = object

# The pickers the page may ask for: purpose -> (title, filters). A purpose not listed is refused.
FILE_PURPOSES = {
    "runner_exe": ("Pick the runner program", [("Programs", "*.exe")]),
    "game_exe": ("Pick the game file (game_scarlett_master.exe)", [("Programs", "*.exe")]),
    "launcher_exe": ("Choose the runner's launcher", [("Programs", "*.exe")]),          # for the engine: launchers.py
}
FOLDER_PURPOSES = {
    "shader_dir": "Pick the runner's shader-replace folder",
    "data_dir": "Choose a data folder for rbench (plain ASCII, no spaces, short)",
    "move_library": "Choose the new folder for the runner library",
    "move_runs": "Choose the new folder for the runs",
    "export": "Choose the folder to export to",
    "data_folder": "Pick a runner's data folder (the folder that holds 7952987A)",
}
# What may open in the default browser: GitHub, and the PortWatch Lab's pages (its report form; lablist.SITE_URL).
URL_PREFIXES = ("https://github.com/", "https://portwatch-vi.xyz/lab/")
ONLY_THESE = "only GitHub addresses and the PortWatch Lab's pages are opened"


class HostBridge(Protocol):
    """What the desktop host offers the API (design 7.3.10)."""

    def pick_file(self, title, filters, folder=None):       # filters: [("Programs", "*.exe")]; the path or None
        ...                                                 # folder: where it opens

    def pick_folder(self, title):                   # the path or None
        ...

    def open_path(self, path):                      # Explorer on a folder (or the file's default program: an
                                                    # .exe would start, so a launcher's folder is given, never itself)
        ...

    def open_url(self, url):                        # the default browser; allowed_url addresses only
        ...

    def window_handle(self):                        # the owner window of an administrator prompt (0: none)
        ...

    def confirm_close(self, busy):                  # "Stop the run and close?" while busy; True: close
        ...


def allowed_url(url):
    """True for an address below one of URL_PREFIXES without user info or an odd port (the only kind the app opens
    in the default browser)."""
    if not isinstance(url, str) or not url.startswith(URL_PREFIXES):
        return False
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    # A path that climbs out ("/lab/../") would leave the part of the site that is allowed.
    return parts.scheme == "https" and parts.port is None and parts.username is None and parts.password is None \
        and "\\" not in url and not any(ord(char) < 33 for char in url) \
        and not any(part in ("..", ".") for part in urllib.parse.unquote(parts.path).split("/"))


class NullBridge:
    """A host without a window: no dialogs (None), opens nothing, no owner window. Records what was asked, so a
    test or a log can see it."""

    def __init__(self):
        self.calls = []

    def pick_file(self, title, filters, folder=None):
        self.calls.append(("pick_file", title))
        return None

    def pick_folder(self, title):
        self.calls.append(("pick_folder", title))
        return None

    def open_path(self, path):
        self.calls.append(("open_path", path))

    def open_url(self, url):
        if not allowed_url(url):
            raise ValueError("%s: %r" % (ONLY_THESE, url))
        self.calls.append(("open_url", url))

    def window_handle(self):
        return 0

    def confirm_close(self, busy):
        return not busy


class ShellBridge(NullBridge):
    """A bridge for a browser session on this PC (tools/dev_server.py, a host without WebView2): folders open in
    Explorer and addresses in the default browser; pickers have no dialog and answer what was set with answer()
    (else None)."""

    def __init__(self, open_things=True):
        NullBridge.__init__(self)
        self.open_things = open_things
        self.answers = {}

    def answer(self, kind, path):
        """What the next pick_file / pick_folder answers (kind "file" or "folder"); None for "cancelled"."""
        self.answers[kind] = path

    def pick_file(self, title, filters, folder=None):
        NullBridge.pick_file(self, title, filters, folder)
        return self.answers.get("file")

    def pick_folder(self, title):
        NullBridge.pick_folder(self, title)
        return self.answers.get("folder")

    def open_path(self, path):
        NullBridge.open_path(self, path)
        if self.open_things and sys.platform == "win32" and os.path.exists(path):
            os.startfile(path)                      # noqa: the user asked for this folder

    def open_url(self, url):
        NullBridge.open_url(self, url)
        if self.open_things:
            import webbrowser
            webbrowser.open(url)
