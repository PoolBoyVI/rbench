# rbench

rbench answers one question for one PC: which of four "runners" of the same game runs it best right now.

It flies the same scripted camera flight in each runner, records every frame the runner presents with Intel
PresentMon, cuts the frames into the six zones of the flight, computes the same figures for every runner, checks
that each run was made under the conditions it claims, and writes a report per run and a side-by-side comparison.

| Runner | What it is | How rbench starts it |
| --- | --- | --- |
| `vodka` | compatibility layer, built from source | `vodka.exe run <game exe> --execute --console series-x` |
| `kovak` | the same family, built from source | `kovak.exe run <game exe> --execute --console series-x` |
| `yotikz` | the same family, built from source | `yotikz.exe run <game exe> --execute --console series-x` |
| `kelvaroq` | a finished product with its own launcher and a built-in benchmark of the same flight | `kelvaroq-cli.exe bench 1 ... --json` |

The first three are called the source runners below. How the flight is made, measured and checked is in
[docs/method.md](docs/method.md). The plan for the first supervised runs on a real PC is in
[docs/first-runs.md](docs/first-runs.md). Third-party work the tool relies on is listed in [NOTICE.md](NOTICE.md).

## What it needs

- Windows 10 or 11 and a console started with "Run as administrator". PresentMon's trace session needs it, so a
  real run refuses to start without it.
- Python 3.12. rbench uses the standard library only.
- PresentMon 2.6.1, the console program `PresentMon-2.6.1-x64.exe` from Intel's PresentMon releases. Its SHA-256
  is pinned in the configuration.
- Kelvaroq installed. Even when only the source runners are measured, the flight's script hook
  (`shvi_core.dll`), the flight plugin (`benchmark_flyover.asi`) and the benchmark save are copied from it.
- The source runners built, with their usual shader caches. A cold cache takes many minutes to fill and makes the
  first run much slower.
- The game's executable.
- A data folder of the game in which the game has been played at least once in a source runner (for example the
  one vodka uses). rbench copies the game's settings profile container from it, so that the game does not show its
  first-run setup screens.
- Visual Studio 2022 Build Tools (C compiler) to build rbench's small `xinput1_4.dll` once.
- Optional: a VISE runtime, the second-choice way to load the flight plugin.
- A screen that shows the game during every run: on a laptop, the lid open (or another screen connected) and the
  display on. On 2026-12-15 two runs of zone 1 with the lid closed and no other screen flew to the end, but
  PresentMon recorded no frame at all, not even of the desktop compositor. The cause, no frame shown on any screen,
  is inferred from those runs and not yet proven with the lid open (details in
  [docs/first-runs.md](docs/first-runs.md), section 0). A closed laptop also cools differently, so such runs would
  not be comparable with lid-open runs anyway. `doctor` and every real run check it; see below.

## Set-up

1. Copy `config.example.json` to `config.local.json` beside `bench.py` and fill in the paths of this PC.
   `%NAME%` references to environment variables are expanded. `config.local.json` is never committed.

   | Key | Meaning |
   | --- | --- |
   | `work_dir` | the work folder: everything rbench creates goes there (hosts, vendor files, runs) |
   | `game_exe` | the game's executable |
   | `presentmon_exe`, `presentmon_sha256` | PresentMon 2.6.1 and its SHA-256 |
   | `fake` | `true` runs a stand-in runner and synthetic frames, for tests without the game |
   | `profile_container` | a data folder of the game that has been played (the folder that holds `7952987A`), or the `SettingsProfileSettings~...` folder itself |
   | `kelvaroq.install_dir`, `kelvaroq.data_dir`, `kelvaroq.game` | where Kelvaroq is installed, its data folder, and the game's number in its library |
   | `kelvaroq.timeout_s` | optional: a fixed time-out for a Kelvaroq run in seconds; `null` uses an estimate from Kelvaroq's plan |
   | `vise.runtime_dir` | optional: where a VISE runtime lies |
   | `runners.<name>.exe` | the runner's installed exe |
   | `runners.<name>.cache_dir` | the runner's shader cache folder |
   | `runners.<name>.shader_replace` | the runner's shader replacement folder, if it has one |
   | `runners.<name>.source_dir` | the runner's source folder; rbench reads its version with `git describe` |

2. In an elevated PowerShell:

   ```
   python -I C:\bench\rbench\bench.py setup
   python -I C:\bench\rbench\bench.py doctor
   ```

   `setup` copies the hook, the plugin, the save and the settings profile container into `<work_dir>\vendor`,
   builds the proxy DLL, and makes a private copy of each source runner in `<work_dir>\hosts`. `doctor` must end with
   `result: ready for a run`. `bench.ps1` does the same for Windows PowerShell 5.1: `.\bench.ps1 doctor`.

The tool is always started as `python -I <repository>\bench.py <command>`; the examples below shorten that to
`bench.py`.

## Commands

| Command | What it does | Example |
| --- | --- | --- |
| `doctor` | shows the state of everything a run needs; changes nothing | `bench.py doctor` |
| `setup [--force]` | vendor files, proxy build, hosts; `--force` copies and builds again | `bench.py setup` |
| `run <runner> [options]` | one benchmark run | `bench.py run vodka --zones 1,2` |
| `summarize <run folder or run id>` | analyses, checks and reports a run folder again | `bench.py summarize 20261215T101500Z-vodka-a` |
| `compare [<run> ...] [--latest] [--preset a] [--out FILE]` | a side-by-side comparison | `bench.py compare --latest --preset a --out C:\bench\compare-a.md` |
| `list` | the runs, newest first, with status, mean frame rate and verdict | `bench.py list` |
| `stop` | emergency stop from a second console, or clean-up after a crash | `bench.py stop` |

Options of `run`:

| Option | Meaning |
| --- | --- |
| `--preset NAME` | `a` (default), `a-taa1`, `b`, or `settings-probe` (the files in `presets\`) |
| `--zones 1,2` or `--zones all` | which zones to fly (default: all six) |
| `--warm` | fly the zones twice in one game session and measure only the second lap |
| `--provider shvi` or `--provider vise` | how the flight plugin is loaded into a source runner (default `shvi`) |
| `--input keys` or `--input script` | how buttons are pressed (default `keys` for `shvi`, `script` for `vise`) |
| `--label TEXT` | free text stored with the run |
| `--dry-run` | prepares the run folder and prints the command line and environment; starts nothing |
| `--settings-xml FILE` | an experiment only: puts a game settings file into the run's data folder (see docs/first-runs.md) |

`--provider`, `--input` and `--settings-xml` do not apply to `kelvaroq`, which flies the route itself.

Examples:

```
bench.py run vodka --dry-run
bench.py run kovak --preset a --zones all
bench.py run yotikz --zones 2,5 --warm --label "after driver update"
bench.py run kelvaroq --preset a
bench.py compare C:\bench\runs\20261215T101500Z-vodka-a C:\bench\runs\20261215T103000Z-kovak-a
```

Exit codes of `run`: 0 complete, 1 failed, 2 wrong arguments, 3 incomplete (some passes finished), 4 refused before
anything was started, 5 aborted (stopped by you, by `bench.py stop`, or because another runner or the game was
started).

The console shows one line per stage with the seconds since the start, for example `[  95.2] plugin anchored: the
game is in the world`. The same lines go to `harness.log` in the run folder. The last lines give the run's status,
the mean of the zones' frame rates and the verdict.

## Reading a report

Each run folder `<work_dir>\runs\<UTC time>-<runner>-<preset>` holds `report.md`. It begins with the verdict:

- **VALID**: every check passed and the frame capture is healthy.
- **VALID, WITH WARNINGS**: the figures stand, with something you should know; the warnings are listed.
- **INVALID**: a check failed, the capture is not healthy, or no measured pass has figures. The figures are shown,
  but they do not describe the run the preset names.
- **NOT CHECKED**: the checks have not run (for example the run was analysed with a missing module).

Then: what was run (runner and version, preset, zones, PC, power, the lid and the screen at the start and the end,
provider), the figures per zone and for all zones pooled, passes without figures and why, the frame capture's health,
how the frames reached the screen (present mode, frames flagged as not displayed, the share of frames held at the 60
fps limit), every check that did not pass with what it expected, what it found and the line it found it in, and for
Kelvaroq our figures beside Kelvaroq's own.

The figure columns: FPS is frames divided by the time they took; `1% low` and `0.1% low` are the frame rate over the
slowest 1 % and 0.1 % of the frames; `p50` to `p99.9` are frame-time percentiles in ms (p50 is the median);
`Over 100 ms` counts frames longer than 100 ms; `Worst` is the longest frame. The definitions are in
[docs/method.md](docs/method.md).

`bench.py list` and the last console line show the same verdict as `report.md`.

## Reading a comparison

`bench.py compare` writes Markdown with these parts:

- **Result**: for each zone and for all zones pooled, the fastest runner, or why none is named. A runner is called
  fastest only when its mean frame rate is more than 3 % above the runner-up's and its median frame time is at
  least 3 % shorter. Two identical runs on the PC this tool was built on differed by up to 2.3 % in a zone's mean,
  and a single long freeze moved one zone's mean by 8 %, so a smaller lead is noise. No lead is named in a zone where
  the title's 60 fps limit held one of the runs (the check `cap.frame_interval_share` warned), because there the
  frame rate says little about the runner.
- **Can these runs be compared?** Every condition that must be equal: route and zones (and warm lap), preset,
  benchmark save, settings profile container, hook, graphics card and driver, display mode, power source and plan,
  the laptop's lid (open or closed: a closed laptop cools differently), what is drawn over the picture, whether the
  game's own settings in force are proven, the game's temporal anti-aliasing field, tool version and frame source.
  Runs that are not valid are not ranked. When the valid runs do not all agree, the largest group of runs that do
  agree is ranked and the others are named with the conditions in which they differ; when no group is the largest,
  nobody is ranked.
- One table per figure group (frame rate, lows, frame-time percentiles, stutter): zones as rows, runs as columns.
- The game's own settings side by side, how the frames reached the screen, and the verdict of each run with its
  reasons and warnings.

Lows, high percentiles and stutter counts moved by tens of percent between identical runs; they are shown for
information and never decide who is fastest.

## What a run does to the PC, and what it never touches

A run, and `setup`, write only inside the work folder:

- `hosts\<runner>-<provider>\`: a private copy of each source runner, with rbench's `xinput1_4.dll` beside the exe.
  That DLL does nothing unless the run's environment asks for it.
- `vendor\`: copies of Kelvaroq's hook, plugin and benchmark save, of the settings profile container, and of the
  VISE runtime.
- `runs\<run id>\`: everything of one run, including the game's data folder for that run.
- `LIVE-RUN.lock` while a run is live, and `LIVE-RUN.stop` while `bench.py stop` asks a run to end.
- `kelvaroq-profiles\`: a Kelvaroq preset file to save by hand, only if a preset names a Kelvaroq profile that is
  missing.

During a run rbench also:

- uses each runner's normal shader cache read-write, as any start of the runner does;
- runs one PresentMon trace session named `bench_pm_frames`, which records the presents of every process with the
  runner's exe name, and stops it at the end;
- keeps the PC awake, brings the runner's window to the front, and presses buttons in that runner only (through
  rbench's virtual controller or the runner's own scripted-input file);
- for Kelvaroq, runs `kelvaroq-cli bench`. Kelvaroq's launcher then plays its benchmark as it always does: it puts
  its own settings into the game's files for the run and restores them afterwards, and writes its run folder under
  `%APPDATA%\Kelvaroq\benchmarks`. rbench only reads Kelvaroq's folders and copies the run into its own run folder.

rbench never writes to the installed runner folders, the runners' own data folders and saves, the game's folder,
Kelvaroq's folders, or source trees, and it changes no Windows setting (power plan, display mode, graphics driver
settings). It ends only processes it started itself: its runner, its PresentMon, and kelvaroq-cli; and, as the last
step of stopping a Kelvaroq run that ignores the stop command, Escape and a close message, the Kelvaroq engine
started by that run. `bench.py stop` never ends a Kelvaroq process; it names any that still run.

A run refuses to start (exit code 4, nothing changed) when another run is live, a runner, Kelvaroq's engine or a
build (cargo, rustc) is running, the console is not elevated, a needed file is missing, or the game's frames could
not be seen on any screen: the laptop's lid closed with no other screen active, or the display switched off. It
warns, and goes on, when the lid is closed with an external screen active (or with screens that cannot be read) or
the display is dimmed. A dry run only reports these. Every run records the lid and the screens at its start and at
its end in `run.json` (`display_state`); a run whose frames could not be seen at either moment is INVALID (check
`run.display`, flag `display_not_shown`), and one whose lid was opened or closed meanwhile gets a warning (flag
`lid_changed`). It stops at once, with status aborted, when the game or another runner is started during the run; it
closes its own runner, never yours.

## How to stop a run

- **Ctrl+C** in the run's console: the run stops in order: the runner is closed, the capture stopped, the run's
  files are analysed, the lock is removed, and the exit code is 5. A second Ctrl+C cuts the waits short.
  **Ctrl+Break** does the same.
- **`bench.py stop`** from a second elevated console: asks the live run to stop and waits for it (up to 2 minutes, 3
  minutes and 20 seconds for Kelvaroq), then ends what is left of ours. It ends with `stop: nothing of ours is left`
  (exit code 0) or says what could not be cleaned up (exit code 1).
- **After a crash** (the console was killed, the PC rebooted): run `bench.py stop` from an elevated console. It ends
  our runner and capture if they still run, marks the run aborted and removes the lock. The next run also removes a
  stale lock and marks its run aborted, but `doctor` will name a capture that is still running.
- **Closing the console window** gives the run about five seconds before Windows ends it: enough for the lock and the
  run record, not always for the capture. Run `bench.py stop` afterwards.
- **Kelvaroq**: the run asks Kelvaroq's own stop command, then presses Escape in the game's window, then closes it.
  If `bench.py stop` reports that Kelvaroq still runs, press Escape in the game's window, which is Kelvaroq's own
  documented way to end a benchmark, and wait for Kelvaroq to close.

## Testing without the game

Each test file runs on its own: `python -I C:\bench\rbench\tests\test_report.py`. To run all of them, run each
`tests\test_*.py` in turn. They need no game, no runner and no Kelvaroq engine. Some read Kelvaroq's installed
documentation or its two built-in benchmark runs when they are on the PC and are skipped otherwise;
`test_presentmon.py` runs PresentMon briefly when the console is elevated; `test_proxy.py` builds small C fixtures
when the Build Tools are installed.

With `"fake": true` in a configuration file, `bench.py --config FILE run vodka --zones 1,2` runs a stand-in runner
(`tests\fake_runner.py`) and synthetic frames through the whole tool in about a minute. Such runs are INVALID on
purpose: the stand-in flies twenty times too fast.

## Repository

```
bench.py, bench.ps1     the launcher and a wrapper for Windows PowerShell 5.1
config.example.json     every configuration key, with example values
rbench\                 the Python package
proxy\                  the C source of xinput1_4.dll and its build script
presets\                the presets
routes\                 the flight route
tests\                  the tests and their fixtures
docs\                   method.md, first-runs.md
```
