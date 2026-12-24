<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# Contributing to rbench

Thank you for helping. A few rules keep rbench fair to measure with and safe to publish.

## Licence of contributions

rbench is licensed under GPL-3.0-or-later. A contribution is accepted under the same licence ("inbound = outbound");
there is no contributor licence agreement. Sign off every commit (`git commit -s`): the `Signed-off-by:` line
certifies the [Developer Certificate of Origin 1.1](https://developercertificate.org), that is, that you wrote the
change or otherwise have the right to submit it under this licence.

Every source file starts with these two lines, in the comment form of its language:

```
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
```

## What must never enter the repository

- Game files, saves, settings profiles, screenshots or captures of the game.
- Binaries of anyone: runners, hooks, plugins, PresentMon, installers. The release workflow builds and fetches what
  the installer bundles, from pinned and verified inputs.
- Text, code or data copied from a closed product, or obtained by reverse engineering one. Work from documented
  interfaces and public sources, and say which ones.
- Anything that describes your PC or you: paths with your user name, machine names, hardware models, driver builds,
  your run ids and measured figures, e-mail addresses. Fixtures are constructed. For paths in tests and examples use
  the neutral roots listed in `tests/publishable-allow.txt` (for example `C:\work`, `D:\cache`, `D:\src`).
- A 64-hex value without an entry in `tests/publishable-allow.txt` that says what it is the hash of (or that it is
  constructed).

One exception, made by the maintainers: the README's section "A real example" and its picture show one real
comparison, with the two runners named and their measured figures, so that a reader sees what rbench produces. It
names no hardware model, driver or run id. No other measured figures belong in the repository, and a change to that
example is the maintainers' decision.

`tests/test_publishable.py` checks these rules on every file the repository holds or would add. Before you push, run
it with your own private deny list as well, a file of literals (your user name, machine name, folder names) kept
outside the repository:

```
set RBENCH_PRIVATE_DENYLIST=C:\Users\someone\rbench-private-deny.txt
python -I tests/test_publishable.py --report
```

A hit of the private list is reported by its line number, never by its text.

## Code

- **Engine** (`rbench/`): Python, standard library only, for Python 3.12 and later (CI runs 3.12 and 3.14; avoid
  features newer than 3.12). No machine path in code: every folder comes from `rbench/paths.py` (Known Folders, or
  `RBENCH_DATA_ROOT` for tests and a portable data folder).
- **Window** (`rbench/web/`): plain HTML, CSS and JavaScript, no framework, no build step, no external address, no
  inline script or style (the page runs under a strict content security policy), and values go into the page with
  `textContent`, never as HTML. Every API path the page calls must exist in `rbench/api.py`'s `ROUTES`.
- **C** (`launcher/`, `proxy/`): built with the Visual Studio 2022 Build Tools, or a newer Visual Studio with the C++
  x64 tools (found by vswhere), reproducible
  (`/Brepro`, no build paths in the binaries).
- Plain words in messages: say what happened, what it means and what to do, without jargon.

## Tests

- Standard-library `unittest`, one file per module: `tests/test_<module>.py`, each runnable on its own as
  `python -I tests/test_<module>.py`.
- All of them: `python -I tools/run_tests.py` (each file in its own process, then the totals). Add `--clean-machine`
  to run them as on a PC without rbench or runners. The total number of tests must never go down; a change that
  alters described behaviour rewrites the test that describes it.
- The page's own script tests (`tests/web/*.test.js`) run through `tests/test_web_scripts.py` when Node.js 18 or
  newer is installed, and are skipped with a sentence when it is not.
- Tests start no game, no real runner, no elevated process and use no network. What needs any of those skips with a
  reason. Tests that read real data of your PC run only when you name folders in `RBENCH_REAL_DATA`
  (separated by `;`), find their files by content, and never name them in the source.
- New fixture data goes into a subfolder of `tests/fixtures/` for its area, with a generator script where the data
  is computed, and holds constructed values only.
- New behaviour comes with a test. A change to a check, a figure or the comparison rules also updates
  [docs/method.md](docs/method.md).

## Runner support

rbench supports runners of one family through one profile (`rbench/runners.py`). To ask for support of another runner,
open a "Runner support" issue: the runner must be open source with a public repository. Say how it is started, its
environment-variable prefix and the lines of its log that matter; a pull request adds a constructed log fixture in
that format, never a log of your PC.

## Pull requests

Keep a pull request to one subject. Describe what changed and why, and how you tested it; the template lists the
checks. Larger changes are best discussed in an issue first.

## Reporting results and bugs

Use the issue forms. Replace folder paths and user names in what you attach, and never attach game files, saves or
another project's binaries.

## Security

Do not open a public issue for a vulnerability: see [SECURITY.md](SECURITY.md).
