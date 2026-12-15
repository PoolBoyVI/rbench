# Notice

rbench's own code (the Python package, the proxy's C source, the presets, the tests and the documentation) is the
work of its authors. This file names the third-party work it relies on and the third-party data it includes.

## Third-party data included in this repository

### The flight route: VIrage

`routes/virage-reference.route.json` contains the zone settings and way-points of the reference track of VIrage, an
open benchmark for the game, taken unchanged from the track as Kelvaroq ships it (Kelvaroq's `tracks.json`, which
names VIrage commit `67c564ae59797324b91905f79396ffd505b72144`). The camera model, the time lines and the tolerances
in the same file were worked out for rbench.

- Origin: https://github.com/VIrage-bench/VIrage, file `tracks/virage-reference.toml` at commit
  `67c564ae59797324b91905f79396ffd505b72144`
- Licence: MIT

```
MIT License

Copyright (c) 2026 The VIrage Team

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

### Test fixtures

`tests/fixtures` holds short excerpts of runner logs, flight event files and camera files of this tool's development
PC, with folder names replaced by neutral ones, and logs constructed in the runners' formats. They are there to test
rbench's checks and contain no game files.

## Third-party work rbench relies on and does not include

None of these is in the repository. `bench.py setup` copies the first two from the user's Kelvaroq installation into
the work folder, together with the licence texts Kelvaroq ships for them.

| Work | Role in rbench | Origin | Licence |
| --- | --- | --- | --- |
| VIrage flight plugin `benchmark_flyover.asi` (by The VIrage Team, modified for Kelvaroq) | flies the camera along the route in every runner | VIrage, https://github.com/VIrage-bench/VIrage, as shipped with Kelvaroq | MIT |
| ScriptHook VI core `shvi_core.dll` and its natives table | the script hook that hosts the plugin | ScriptHook VI, https://github.com/modpapi/scripthook-vi, as shipped with Kelvaroq; it contains Dear ImGui (MIT), MinHook (BSD-2-Clause), Zydis and Zycore (MIT); its natives table is CC BY 4.0 | GPL-3.0 (upstream: GPL-3.0-or-later) |
| The benchmark save | the game state every run starts from | shipped with Kelvaroq | Kelvaroq's terms |
| Kelvaroq and `kelvaroq-cli` | one of the four runners; flies the route itself | the user's Kelvaroq installation | Kelvaroq's licence (`LICENSE.txt` in its installation) |
| Intel PresentMon 2.6.1 (`PresentMon-2.6.1-x64.exe`) | records every presented frame | https://github.com/GameTechDev/PresentMon, release v2.6.1 | MIT |
| VISE (optional, version 0.6.0) | second-choice way to load the plugin into a source runner | https://github.com/letilav0/VISE | MIT |
| vodka, Kovak, yotikz | the three source runners measured | built from their sources by the user | their own licences |
| The game | what every runner runs | the user's copy | its publisher's terms |
| Python 3.12 standard library | rbench's runtime | https://www.python.org | PSF License |
| Microsoft C/C++ Build Tools and C runtime | build the proxy DLL, which links the C runtime statically | Visual Studio 2022 Build Tools | Microsoft's licence terms |

rbench starts the hook through its own proxy DLL and reads the plugin's documented environment variables and output
files; it does not modify the hook or the plugin.
