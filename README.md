# rbench

rbench measures how well a "runner" of a game runs it on your PC, and compares runners with each other. A runner is
a program that starts the game: a compatibility layer, a port, or a build of either. rbench is not tied to any one
of them and names none: you point it at the runners you have.

It records every frame a runner presents with Intel PresentMon, works out the same figures for every runner, checks
that each run was made under the conditions it claims, and writes a report per run and a side-by-side comparison.
No game files and no runners are included or downloaded.

## Which branch to use

| Branch | What it holds |
| --- | --- |
| `app` | **the current rbench (0.2.0)**: a desktop app with a setup wizard and a runner library, a route flight for runners it can drive, and a timed run that records any runner while you play. Start there: its README is the user's guide. |
| `main` (this branch) | the first form (0.1.0): a command-line harness written for one PC and a fixed set of runners. It is kept for the record and is not developed further. |

## This branch in short

The command-line form flies one scripted camera route in each configured runner, cuts the recorded frames into the
route's zones and reports frame rate, lows, frame-time percentiles and stutter per zone.

- It needs Windows 10 or 11, an elevated console, Python 3.12 (standard library only), PresentMon 2.6.1 and the
  game's own executable.
- The runners and every path are named in `config.local.json`, made from `config.example.json`. That file is never
  committed.
- It is started as `python -I bench.py <command>`:

  | Command | What it does |
  | --- | --- |
  | `doctor` | shows the state of everything a run needs; changes nothing |
  | `setup [--force]` | prepares the work folder |
  | `run <runner> [--preset NAME] [--zones 1,2] [--warm] [--label TEXT] [--dry-run]` | one benchmark run |
  | `summarize <run>` | analyses, checks and reports a run folder again |
  | `compare [<run> ...] [--latest]` | a side-by-side comparison |
  | `list` | the runs, newest first |
  | `stop` | emergency stop from a second console, or clean-up after a crash |

- Every run gets a verdict (valid, valid with warnings, invalid, not checked) with its reasons. A runner is called
  faster only when its lead is larger than the noise between identical runs.
- A run writes only inside its work folder. It never writes to a runner's own folders, the game's folder or a
  Windows setting, and it ends only processes it started itself.

How the route is flown, measured and checked is in [docs/method.md](docs/method.md). Third-party work the tool
relies on is listed in [NOTICE.md](NOTICE.md).

The code, documents and tests of this branch were written for the runners of its time and still name them. The
`app` branch works with any runner.
