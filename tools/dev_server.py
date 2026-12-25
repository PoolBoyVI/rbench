# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""Serve the app's page and API to a normal browser, in fake mode (for the UI's work, WP-H).

    python -I tools\dev_server.py --fake [--data <folder>] [--demo] [--setup-done] [--port N] [--web <folder>]
                                         [--pick-folder <path>] [--pick-file <path>] [--open] [--seconds N]

It prints a start address with a one-time secret (http://127.0.0.1:<port>/?k=...); open it in a browser (or pass
--open). The browser then holds the session cookie; a second browser needs a second address: press Enter in this
console for a new one.

Fake mode only: runs use the fake runner, the capture is synthetic, and the network, toolchain and administrator
actions are simulated (rbench/api.py). Nothing of this PC's real data is read or written:

  * the data root is --data, else a new folder in the system's temp folder (removed at the end unless --keep);
  * LOCALAPPDATA and APPDATA point into the data root for this process, so the save and profile scans and the
    runtimes see an empty, made-up user profile;
  * no window, Explorer or browser opens unless --open (the start address) or --shell (Open folder, Open logs and
    GitHub links) is given; the pickers answer --pick-folder / --pick-file (else "cancelled").

--demo copies the constructed runs of tests\fixtures into the runs folder, so the Runs, Compare and Run screens
have something to show, and makes the ten constructed runs of tests\fixtures\advanced\make_runs.py there (runs with
frame files, logs of the game and memory readings, about 60 MB), so the Advanced screen has too. --setup-done marks
the setup as done (the main screens instead of the wizard).

To see the Advanced screen's Live view in fake mode, set two environment variables before the start and fly a job
from the Run screen: RBENCH_FAKE_LIVELY=1 (the fake runner's own figures move as a real runner's do: its frame
rate, shaders being built, a hitch) and RBENCH_FAKE_GROW=1 (the fake capture's frame file grows while a run flies).
Only with RBENCH_FAKE_GROW=1 does the dialog "Page settings" offer the switch "Measured frames while a run flies",
and only such a fake run shows measured frames while it flies. A real run never does: the recorder keeps the frame
file for itself while it writes (found on a real PC with tools\probe_frame_file.py), so rbench does not read
that file before the run ends, and a real rbench has no such switch.
"""
import argparse
import os
import shutil
import sys
import tempfile
import threading
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURE_RUN_SETS = (os.path.join("tests", "fixtures", "compare", "repeats"),
                    os.path.join("tests", "fixtures", "compare", "spread"),
                    os.path.join("tests", "fixtures", "compare", "single"),
                    os.path.join("tests", "fixtures", "series"))


def _usable_base(path):
    return bool(path) and " " not in path and path.isascii() and len(path) <= 60


def make_data_root(path=None):
    """(folder, made): the data root given, else a new short folder in the temp folder."""
    if path:
        path = os.path.abspath(path)
        os.makedirs(path, exist_ok=True)
        return path, False
    base = tempfile.gettempdir()
    if not _usable_base(base):
        sys.path.insert(0, REPO)
        from rbench import paths
        base = paths.short_form(base) or base
    return tempfile.mkdtemp(prefix="rbench-dev-", dir=base), True


def isolate_profile(root, environ=None):
    """Point LOCALAPPDATA and APPDATA of this process into the data root (an empty made-up user profile)."""
    environ = os.environ if environ is None else environ
    for name, folder in (("LOCALAPPDATA", "Local"), ("APPDATA", "Roaming")):
        target = os.path.join(root, "_profile", folder)
        os.makedirs(target, exist_ok=True)
        environ[name] = target


def fake_config(root, setup_done=False):
    """The configuration of a fake-mode session over the data root (settings.json there, written by Settings)."""
    from rbench import config
    os.environ["RBENCH_DATA_ROOT"] = root
    os.environ.pop("RBENCH_CONFIG", None)
    cfg = config.load_config(environ=os.environ)
    cfg["fake"] = True
    config.ensure_data_root(cfg, os.environ)
    if setup_done and not cfg.get("setup_done"):
        config.save_cfg_settings(cfg, {"setup_done": True})
    return cfg


def copy_demo_runs(cfg, repo=REPO):
    """Copy the constructed fixture runs into the runs folder (those not there yet); returns their ids."""
    from rbench import paths
    runs = paths.runs_dir(cfg)
    os.makedirs(runs, exist_ok=True)
    copied = []
    for relative in FIXTURE_RUN_SETS:
        folder = os.path.join(repo, relative)
        if not os.path.isdir(folder):
            continue
        for name in sorted(os.listdir(folder)):
            source = os.path.join(folder, name)
            if not os.path.isfile(os.path.join(source, "run.json")):
                continue
            target = os.path.join(runs, name)
            if not os.path.exists(target):
                shutil.copytree(source, target)
                copied.append(name)
    try:
        from rbench import report
        for name in copied:
            try:
                report.write_report(os.path.join(runs, name))
            except Exception:
                pass
    except ImportError:
        pass
    return copied


def make_demo_runs(cfg, repo=REPO):
    """Make the constructed runs of the Advanced screen in the runs folder (those not there yet); returns their
    ids. They are made in code by tests/fixtures/advanced/make_runs.py: nothing of them is committed."""
    from rbench import paths
    folder = os.path.join(repo, "tests", "fixtures", "advanced")
    if folder not in sys.path:
        sys.path.insert(0, folder)
    import make_runs
    runs = paths.runs_dir(cfg)
    made = make_runs.write(runs)
    try:
        from rbench import report
        for name in made:
            try:
                report.write_report(os.path.join(runs, name))
            except Exception:
                pass
    except ImportError:
        pass
    return made


class DevBridge:
    """The host bridge of a browser session (hostbridge.ShellBridge): pickers answer the paths given on the command
    line, and folders and links open only with --shell."""

    @staticmethod
    def make(shell, pick_folder=None, pick_file=None):
        from rbench import hostbridge
        bridge = hostbridge.ShellBridge(open_things=shell)
        bridge.answer("folder", pick_folder)
        bridge.answer("file", pick_file)
        return bridge


def parse(argv):
    parser = argparse.ArgumentParser(description="Serve rbench's page and API to a browser in fake mode (WP-H).")
    parser.add_argument("--fake", action="store_true", help="fake mode (required: the only mode of this tool)")
    parser.add_argument("--data", help="the data root (default: a new folder in the temp folder)")
    parser.add_argument("--keep", action="store_true", help="keep a temp data root at the end")
    parser.add_argument("--demo", action="store_true",
                        help="copy the constructed fixture runs into the runs folder and make those of the "
                             "Advanced screen")
    parser.add_argument("--setup-done", action="store_true", help="mark the setup as done")
    parser.add_argument("--port", type=int, default=0, help="the port (default: one the system picks)")
    parser.add_argument("--web", help="the page's folder (default rbench\\web)")
    parser.add_argument("--pick-folder", help="what the folder picker answers (default: cancelled)")
    parser.add_argument("--pick-file", help="what the file picker answers (default: cancelled)")
    parser.add_argument("--shell", action="store_true", help="Open folder / Open logs / GitHub links really open")
    parser.add_argument("--open", action="store_true", help="open the start address in the default browser")
    parser.add_argument("--seconds", type=float, default=None, help="stop after this many seconds (tests)")
    parser.add_argument("--no-input", action="store_true", help="do not read Enter for new start addresses")
    parser.add_argument("--fake-speed", default="10", help="RBENCH_FAKE_SPEED for fake runs (default 10)")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse(sys.argv[1:] if argv is None else argv)
    if not args.fake:
        print("dev_server serves fake mode only (--fake); the real app is started by its launcher.", file=sys.stderr)
        return 2
    root, made = make_data_root(args.data)
    isolate_profile(root)
    os.environ.setdefault("RBENCH_FAKE_SPEED", str(args.fake_speed))
    if REPO not in sys.path:
        sys.path.insert(0, REPO)
    from rbench import server
    from rbench import api as api_module
    cfg = fake_config(root, setup_done=args.setup_done)
    demo = copy_demo_runs(cfg) if args.demo else []
    constructed = []
    if args.demo:
        try:
            constructed = make_demo_runs(cfg)
        except Exception as error:              # the page is worth serving without them
            print("  demo runs : those of the Advanced screen could not be made (%s: %s)"
                  % (type(error).__name__, error), flush=True)
    bridge = DevBridge.make(args.shell, args.pick_folder, args.pick_file)
    app = api_module.Api(cfg, bridge=bridge)
    httpd = server.AppServer(app, web_dir=os.path.abspath(args.web) if args.web else server.WEB_DIR,
                             port=args.port)
    url = httpd.start()
    app.startup(background=False, check_updates=False)
    print("rbench dev server (fake mode)", flush=True)
    print("  data root : %s%s" % (root, " (temporary)" if made and not args.keep else ""), flush=True)
    if args.demo:
        print("  demo runs : %d copied, %d made" % (len(demo), len(constructed)), flush=True)
    print("  open      : %s" % url, flush=True)
    print("  (Enter: a new start address; Ctrl+C: stop)" if not args.no_input else "  (Ctrl+C: stop)", flush=True)
    if args.open:
        import webbrowser
        webbrowser.open(url)
    done = threading.Event()

    def read_input():
        while not done.is_set():
            try:
                line = sys.stdin.readline()
            except (OSError, ValueError):
                return
            if not line:
                return
            print("  open      : %s" % httpd.new_secret(), flush=True)

    if not args.no_input and sys.stdin is not None:
        threading.Thread(target=read_input, name="dev-input", daemon=True).start()
    try:
        deadline = None if args.seconds is None else time.monotonic() + args.seconds
        while deadline is None or time.monotonic() < deadline:
            time.sleep(0.2)
    except KeyboardInterrupt:
        pass
    finally:
        done.set()
        httpd.close(timeout_s=10)
        if made and not args.keep:
            shutil.rmtree(root, ignore_errors=True)
        print("stopped", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
