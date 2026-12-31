<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# How rbench measures

This describes what rbench does in a run and why, so that its figures can be judged without reading the code. The
[user guide](user-guide.md) describes the screens; this page describes the method behind them.

## 1. The flight

Every runner flies the same route, `virage-reference`: six zones of a scripted camera flight through the game's
world, 449 seconds of measured flight in all.

| Zone | Name | Seconds | Camera path |
| --- | --- | --- | --- |
| 1 | island-road | 60 | a straight line |
| 2 | downtown | 60 | a straight line |
| 3 | coast | 60 | a straight line |
| 4 | port-road | 51 | a straight line |
| 5 | house | 46 | a smooth curve through way-points |
| 6 | fast-drive | 172 | a smooth curve through way-points |

Each zone is flown as one pass. A pass moves the player to the zone's start, waits 14 seconds while the world loads
around it (the warm-up), then flies a script camera along the zone's path at a fixed speed with a 50 degree field of
view. The clock is set to 12:00 at the start of the pass and to 22:00 at the half-way point, so every zone is seen by
day and by night, and the weather is one for the whole flight. Some runners carry a fix of their own for the story game
that lets the game change a weather that stays set; rbench switches it off for its flights (`<PREFIX>_WEATHER_FIX=0`,
when the runner's program has that name), and reads the weather back during the flight. The camera's position depends
on the time since the flight began, not on the number of frames, so a slow runner shows the same places at the same
moments as a fast one, with fewer pictures.

The route's weather is sunny. A job may ask for overcast, fog or rain instead: the plugin then sets that weather in
every pass, which gives the run another fingerprint, so it is ranked only with runs in the same weather. The game
leaves most falling rain out while the player roams free, and some runners bring it back. For a rainy flight rbench
switches that on (`<PREFIX>_RAIN_FIX=1`, when the runner's program has the name) and does not rank a runner with the
switch against one without it. The run's checks say which weather the game showed and whether the runner's log speaks of
falling rain.

A job may ask for screenshots: three of every zone, at 25, 45 and 75 % of its flight. They are taken in the warm lap
only, because copying the screen can hold the game up for a moment; the measured lap has none, so runs with and without
them are ranked together. rbench counts the moment from the flight's own start mark, so two runs show the same place to
within a frame or two; cars, people and clouds are never the same twice. A picture is a copy of the screen, so rbench
looks for windows of other programs over the game before and after each one, and keeps none that shows such a window.
The moments lie away from those at which the route changes the clock.

The route is VIrage's reference track (an open benchmark route for this game, MIT licence, commit `67c564ae`).
`routes/virage-reference.route.json` is generated from VIrage's track files by `tools/make_route.py`: it holds their
zone settings and way-points unchanged, a model of the camera's path derived from the flight plugin's source, and the
tolerances rbench uses to check each flight. [NOTICE.md](../NOTICE.md) has the licence. A run records the route's
**fingerprint**: a hash over exactly what the plugin receives (the zone settings and the way-point files), so that
regenerating the file's descriptive parts does not make old and new runs look different.

### Two ways to start

A flight starts in one of two ways.

- **From the benchmark save.** The game loads a copy of your save, and the flight code takes over when the player
  stands in the world. This is the default, and every flight the window starts is of this kind.
- **As a new game.** No save is used. The game starts from its beginning, and the flight code takes it into the world
  by itself. Only the command line offers this start: `rbench-cli run <runner> --provider virage`.

The new game is a first version. Its parts have flown in one trial on one PC that has no antivirus program: all six
zones, on two runners. That trial was started by hand, with rbench's proxy, VIrage's flight file and the variables
that rbench now sets by itself. The command itself has not flown a game yet, and nothing more is proven, so the
benchmark save stays the default and the recommended way for now.

Both starts fly the same zones with the same settings. They are still two different flights, and rbench never ranks
one against the other ([section 9](#9-comparing-runs)). Three things differ in what the route gives a run:

- **The start height of the straight zones.** In zones 1 to 4 the camera's line begins 0.6 m above the place where
  the game puts the player after the warm-up, and that place depends on the start. After a save the player stands
  1.027 m above the zone's start point; in a new game, 0.942 m. Both values are measured: the first on rbench's own
  flights from a save, the second on 2026-12-23 on seven flights of two runners that the flight file of VIrage 0.7.3
  started as a new game. One second into such a flight the camera lay about 0.084 m below the line of a save start,
  more than the check's limit of 0.05 m; at the end of the zone the two lines meet. So the route file holds one start
  point for each start, the camera check judges a flight against the line of its own start, and the limit is the
  same for both. The second value is to be measured again on the first new-game flights rbench itself records, and
  for every later version of the flight file.
- **The fingerprint.** The text that is hashed begins with one line that says which kind of flight it is:
  `rbench-route-fingerprint-1` from a save, `rbench-route-fingerprint-new-game-1` for a new game. For a new game a
  second line follows, `flight_file=` and the SHA-256 of the flight file the run used. A new game therefore never has
  the fingerprint of a flight from a save, and two versions of the flight file never share one.
- **The start-up wait.** The flight code is told how long it may wait for the game to reach the world
  (`BENCHMARK_SCENARIO_STARTUP_TIMEOUT`): 300 seconds from a save, 1800 seconds in a new game, the value the trial
  flew with. The value is part of what the fingerprint hashes. rbench gives a runner 1200 seconds to start. The first
  start of a runner makes tens of thousands of shaders and can take longer on some PCs, so the 1200 seconds count
  again from every line of the runner's log that shows fewer shaders left to make than any before it (the last hundred
  aside; when a thousand or more come in anew, the count of the fewest starts again). A start ends after 3600 seconds
  in any case, and in a new game after 1800, so that it is always rbench's own deadline that ends one that takes too
  long.

### What makes the flight

**From a save**, the flight is made by VIrage's plugin `benchmark_flyover.asi`, hosted by the script hook
`shvi_core.dll` (ScriptHook VI's core). Both come in rbench's **hook pack**, built from public source in the hook
pack's own repository and installed with rbench; rbench checks every file of the pack against its recorded SHA-256
before each run.

**As a new game**, the flight is made by VIrage's **flight file**, `virage.dll` of VIrage's release 0.7.3
(GPL-3.0-or-later; [NOTICE.md](../NOTICE.md) names its licences and its source). It is no part of rbench and is not
installed with it. `rbench-cli virage install` downloads that one release from VIrage's page on GitHub when you ask,
checks it against the SHA-256 values rbench was built with, and keeps the flight file, its licence texts, the
release's README and its manifest in the data folder, unchanged. Each such run gets its own copy in the run folder,
checked against the same value when it is made and once more just before the runner is started. The flight file needs
no script hook and no save. Once it is loaded into the runner it changes the game in the runner's memory, for the time
of the run: the game shows no start screens, starts a new game, skips its opening, writes no save and draws none of
its own on-screen display. It does this only to the version of the game it knows. When the game in the runner is
another one, it says so and changes nothing, and rbench ends the run with that reason.

Both read their settings from the same `BENCHMARK_*` environment variables and write the same two kinds of file into
the run folder. Where this page says "the plugin" from here on, it means whichever of the two flew the run.

- `scenario.jsonl`, one line per event, each with the value of Windows' high-resolution counter
  (QueryPerformanceCounter, the clock PresentMon uses as well): `anchor` when the game is in the world, then for each
  pass `pass`, `setup`, `phase warmup`, `phase flight`, `checkpoint quarter`, `checkpoint half`,
  `checkpoint three_quarters`, `finish flyover`, and at the end `finish session`;
- `p<n>-flight-camera.csv`, the camera's position about once a second during the flight of pass n.

The flight file leaves two more traces. It writes `virage-loaded.txt` into the run folder, one short text that says
how it was started. And it tells what it does in lines marked `virage:` in the runner's output, which rbench keeps in
`runner.log`. The flight file can also record frames or count inside the game when it is asked to. rbench never asks:
it measures from outside the game, as in every run, and checks afterwards that nothing of the kind happened
(`hook.no_capture`).

## 2. How the flight gets into a runner

The runners do not start the hook themselves. rbench copies the runner build's files into a **host folder** of its own
library (one stable folder per build, so that the runner's warm shader cache stays valid) and puts its own small
`xinput1_4.dll` beside the runner's program: the **proxy** (C source in `proxy\`). The runner loads it at start, as it
loads the system's game-controller library (a runner that loads that library by its own code, a little later, takes
the proxy the same way; rbench accepts such a runner when its program shows that it does, and says so). When the run's
environment asks for it, the proxy loads the hook from the run's own `shvi\` folder (the core, its native table and
the plugin, copied from the verified hook pack, with the hook's overlay and crash helper switched off) and calls its
documented start function; the hook then loads the plugin. Without that environment the proxy only passes controller
calls on to Windows. This way is the provider `shvi`. A second way, `vise`, loads the same plugin through the VISE
runtime (downloaded on request); it is less proven and used only when chosen. Both start from the benchmark save.

The third provider, `virage`, is the one that starts a new game. It uses the same proxy in the same host folder as
`shvi`: a host folder of its own would make the first flight of every build slow again, because the folder is part
of what a runner keeps its shader cache for. Here the proxy loads the run's copy of VIrage's flight file from the
run's own `virage\` folder and calls nothing in it: the file starts its work by itself as soon as it is loaded.
Nothing but the proxy is put beside the runner's program. The proxy writes what it loaded, and whether Windows let
it, into `proxy.log` in the run folder.

What is pressed depends on the start. **From a save**, the game stops at a screen that waits for a button before it
loads the save. From 15 seconds after the start, rbench presses accept every 5 seconds until the plugin reports
`anchor`. During the flight it nudges the camera stick left and right every 25 seconds, because the game switches to
a cinematic idle camera after some time without input; the scripted camera ignores the nudge. The presses go through
the proxy's virtual controller (`--input keys`, the default: rbench appends lines to a keys file that the proxy
follows) or through the runner's own scripted-input file (`--input script`: all presses written in advance). **In a
new game** nothing is pressed and nothing is nudged: the run has no virtual controller, no keys file and no
scripted-input file (`--input none`, the only input that goes with `virage`).

Each run gets:

- a **fresh data folder**. From a save it holds the benchmark save and the game's settings profile container, both
  copied from the snapshots taken in the [setup wizard](user-guide.md#setup), so that the game shows no first-run
  screens and every runner starts from the same state. In a new game it holds no save, and the profile container
  when you have one. Without a container such a run goes on with a warning, and is ranked only with runs that had
  none either. Just before the game starts, rbench looks into the folder once more and records the name of any save
  it finds there (`save.slots_before` in `run.json`). A save found then ends the run before the game is started,
  because a game that finds a save may load it and not start anew; the check `save.none` reads the same list;
- the runner's `settings.ini`, written from the preset;
- an **environment built from scratch** for the runner: every inherited variable of the runners, the plugin, VISE,
  VIrage and rbench is removed first; then the data folder, the runner's shader cache, its shader-replace folder
  (when the build has one), the shared DLSS and Streamline folders, the preset's variables (such as the output size
  and the DLSS model), the plugin's `BENCHMARK_*` block and the proxy's variables are set. With a save, the plugin
  gives the character 12 seconds to settle before the first pass, as VIrage's own runner does. A new game has no
  such wait. It gets three variables for the flight file instead (`VIRAGE_FLIGHT=1`, `BENCHMARK_BOOT_FALLBACK=1`
  and `BENCHMARK_GAME_EXE` with the path of your game file, by which the flight file finds the game in the
  runner), and `RBENCH_HOOK_ENTRY=-`, which tells the proxy to load the file and call nothing. rbench never sets a
  variable that makes the flight code record frames, count inside the game or scout a route.
  `rbench-cli run <runner> --dry-run` prints the command line and every variable.

Before a new game is prepared, rbench checks the flight file and the game file. The flight file must be downloaded
and still be the file rbench pins. The game file must be the build Setup accepts (a 64-bit program with the expected
build stamp and image size), because the flight file gives up when the game in the runner is not the one that path
names. A run that fails one of the two is refused before anything is made. The hook pack is not asked: such a run
uses nothing of it.

The runner is started as `<host>\<program> run <game exe> --execute --console series-x`, with standard rights by
default (a lowered token when rbench itself runs as administrator), inside a job object that ends it if rbench ends.
Its output goes to `runner.log`. rbench follows `runner.log`, the hook's log and `scenario.jsonl`, enforces a deadline
for every step, and aborts the run as soon as another runner from your library is started on the PC. After the last
flight it posts a close message to the runner's window and ends the runner by force only if it does not close within 20
seconds.

A new game has no hook's log. In its place rbench reads the proxy's line in `proxy.log` that says the flight file
was loaded, the flight file's own mark `virage-loaded.txt`, and the flight file's lines in `runner.log`. Three
things can end such a start early, each with one sentence that says why:

- the proxy says that it could not load the flight file, or the file was not loaded and started within 180 seconds;
- the flight file says that it cannot go on, for example because the game in the runner is not the version it
  knows. The run ends at once;
- the flight file was loaded but does not say that it changed the game. rbench waits 120 seconds for that, counted
  from the runner's own line that the game is in its memory; for a runner that prints no such line, the start-up
  deadline decides. When the file is loaded only after that line, the 120 seconds count from the moment it is
  loaded. The likely reasons are a runner that loads its controller library late, so that the flight file comes too
  late to change the game, or a game of another build.

From the `anchor` event on, both starts are watched in the same way, except that nothing is pressed or nudged in a
new game. What the flight file must say, and in which order, is a table for each version of the file that rbench has
pinned ([section 8](#8-the-checks)).

## 3. The warm lap

With the warm lap (on by default), every chosen zone is flown twice in one game session; the first lap lets the
runner prepare the pipelines and data the route needs and is not measured. Without it, a runner that meets a scene
for the first time often makes pipelines inside the measured window, which the check `clean.pipelines` fails.

## 4. What PresentMon records

Every frame is taken from Intel PresentMon 2.6.1, the same for every runner. rbench starts it before the runner:

```
PresentMon-2.6.1-x64.exe --process_name <runner program> --output_file <run>\presentmon-frames.csv
                         --v1_metrics --qpc_time --no_console_stats --session_name rbench_pm_frames
```

PresentMon needs administrator rights for its event trace. In the installed app it is started by the **capture
helper** `rbench-capture.exe`, the only elevated part of rbench (one prompt per app session); it runs only the
bundled PresentMon after checking its hash and signature, writes into its own folder and hands the files to the run
afterwards. When rbench itself runs as administrator, PresentMon is started directly. Each run records which way was
used (`capture.backend`).

PresentMon writes one row per call of the DXGI `Present` function by any process with that program name. The columns
used are the process id, the swap chain, `QPCTime` (the counter value at the start of the `Present` call, the same
clock as the plugin's events), `msBetweenPresents`, `Dropped`, `PresentMode`, `AllowsTearing`, `msInPresentAPI` and
`msGPUActive`. Before the stop command rbench reads the trace session's own counters of lost events and buffers,
because PresentMon does not report them when it is stopped from outside.

PresentMon runs at high priority, with Windows' power-saving slowdown switched off for it: what it cannot read in
time Windows drops, and the frames with it. The run record keeps the processor time it used and its priority next
to the game's (`capture.capture_cpu_s`, `capture_priority`, `runner_priority`).

PresentMon keeps `presentmon-frames.csv` for itself while it records: no other program can open the file until it
has stopped. That was tried on a real PC during a flight (`tools\probe_frame_file.py` is the probe). So rbench never
reads the frame file while it is recorded, with either way of starting PresentMon. During a run the Advanced tab's
Live view shows the game's own figures, which the game writes into its log; the measured frames come when the run
ends. Only a fake-mode run, whose frames are made up, can show them while it flies.

From the file rbench keeps the rows of the runner's process, and of those the swap chain with the most presents. The
capture is healthy when PresentMon and its stop command ended with code 0, nothing was lost, the file has the exact
header, the time stamps rise strictly and agree with `msBetweenPresents`, the rows are from the runner's program, the
capture began before the first flight and ended after the last, no other swap chain presented inside a measured
window, every measured window holds frame times, and the frames of every measured flight reached the screen. An
unhealthy capture makes the run invalid. Two rules need numbers: a flight counts as unseen when more than half of its
frames were never shown and fewer than 20 a second were (another window lay over the game); and frames whose stamps are
out of order while the game still loads are left out, as long as all of them lie before the first flight.

**The game must be shown on a screen.** PresentMon records presented frames; when no frame is shown anywhere (a
laptop's lid closed with no other screen active, or the display switched off), it records nothing, and a closed
laptop also cools differently from an open one. rbench therefore reads the lid, the console display and the active
displays before a run and at its end: a run is refused when the lid is closed and no other screen is active, or the
display is off, and `run.json` records the state at the start and at the end (`display_state`). A run whose frames
could not be seen is invalid (check `run.display`), and one whose lid was opened or closed during the run gets a
warning.

## 5. Cutting frames into zones

A pass's measured window runs from its `phase flight` event to its `finish flyover` event, both included. Its
frames are the presents whose counter value lies in the window, in time order. The frame time of a present is the
time since the previous present in the same window; the first present of a window has none, so the interval that
straddles the start is not used.

A pass counts only when all eight of its events (`pass`, `setup`, `phase warmup`, `phase flight`, the three
checkpoints, `finish flyover`) are in the file in the plugin's order and their time stamps do not go backwards. The
supervisor stops a run whose events leave that order, and the analysis gives such a pass no figures.

## 6. The figures

For one window, with n frame times sorted in ascending order and summed in that order:

| Figure | Definition |
| --- | --- |
| Samples | n, the presents in the window minus one |
| FPS (`fps_mean`) | 1000 x n / (sum of the frame times in ms): frames divided by the time they took |
| p50, p95, p99, p99.9 (ms) | nearest rank, no interpolation: the value at position ceil(p x n) of the sorted list |
| 1% low (`low_1pct_fps`) | 1000 / (sum of the k longest frame times / k), k = ceil(n x 0.01): the frame rate over the slowest 1 % |
| 0.1% low (`low_0_1pct_fps`) | 1000 x k / (sum of the k longest frame times), k = ceil(n x 0.001) |
| Over 100 ms | the number of frame times above 100 ms |
| Worst (ms) | the longest frame time |
| Displayed FPS | all presents in the window divided by the window's length (from whole nanoseconds of its two marks) |

FPS and the percentiles are the definitions of VIrage's own recorder.
`tests/fixtures/golden/` holds a constructed run whose every figure was worked out by hand; the tests check rbench
against it exactly.

"Mean of zones" is the plain average of the zones' FPS, each zone the same weight: the headline figure of a run and
the figure a comparison ranks on. "All zones (pooled)" applies the formulas to the frame times of all measured zones
together, so a long zone weighs more; it is shown as information.

The report also shows, per zone and only as information: the share of presents PresentMon flagged as not displayed,
the present modes, whether tearing was allowed, the share of frame times within 0.5 ms of 16.667 ms (the title's 60
fps interval), and the median time on the graphics card and inside the `Present` call.

A run also records the most memory the game used in the measured lap: its video memory and its RAM (Windows' working
set), and how full the graphics card was with all programs together. rbench reads Windows' counters every two
seconds, outside the game and only during measured flights. A timed run has the game's own two figures, read once a
second. They are information and never decide a ranking.

The Advanced page adds figures that need every frame of a zone. rbench works them out the first time it reads a
run's frame file and keeps them outside the run folder; they never decide a ranking.

| Figure | Definition |
| --- | --- |
| Stutters | the number of frame times more than 2 times the zone's median frame time and more than 4 ms longer than it. The median here is the middle value of the sorted frame times, for an even count the mean of the middle two. A timed run uses the same rule on its whole recording |
| Time lost to stutters (ms) | the sum, over those frames, of the frame time minus that median |
| Unevenness (%) | 100 x (p75 - p25) / p50 of the zone's frame times, the three by nearest rank as above: the width of the middle half over the middle value. Long single frames do not move it; they are the stutters |
| Reports with shaders being built | of the game's own reports inside the zone (it writes one into its log about every 5 seconds), those that say shaders were being built; with them the largest number being built at once, and the game's own hitch lines and "draw waited for a shader" lines, counted as the check `clean.pipelines` counts them |
| Frames never shown (%) | the share of presents in the window that PresentMon flagged as not displayed. A pass's seconds can add up to one less: the first present of the window belongs to no frame of the pass |

A run's stutters and its time lost are the sums over its measured zones; its unevenness is the plain average of
the zones' values. The frame chart of the Results page marks spikes by a rule of its own (at least 50 ms and at
least 2.5 times the zone's median); the game's hitch lines are the game's own account. The three are not the
same count.

A candle of the Advanced page's chart is one stretch of a flight: one second in a zone, shorter when you zoom
in, longer in the whole run (the chart says how long). Its thin line
runs from the shortest to the longest frame time of the stretch, its box holds the middle half (p25 to p75), and
the mark in the box is the median, all by nearest rank inside the stretch. A candle is drawn solid when the
stretch holds at least one stutter. A stretch left over at the end of a flight is joined to the one before it
when it is shorter than half a stretch. The warm lap can be looked at there and is not measured.

When two rows are set against each other, the change shown is 100 x (figure - base) / base. It is called faster or
slower only by the rule a lead is called with (section 9): the faster of the two must lead by 3 % in the frame
rate, counted as 100 x (faster - slower) / slower, and its median frame time must be 3 % shorter, counted the same
way. Short of that it is "within the noise" or "no clear change". Because the word is counted on the slower of the
two and the figure on the base, the two can differ by a tenth of a per cent at the limit (a row that shows -2.9 %
can read "slower"): the page says that a change "under about 3 %" counts as the same. Rows that Compare would not
rank together are still set against each other, with the fields that differ named beside the figure.

A build as the base is what Compare takes for a build when no run is chosen, found by the same rule (section 9):
of the build's flights the newest valid one and the other finished runs of its job, that is the repeats of the
build's last job that has a valid flight; of those the valid ones, without a repeat whose blocking conditions
differ from the others'. Each of its figures is the median of these runs, and their repeat spread is the noise
besides the 3 %. Flights of an older job of the build are not part of it. "The build before" is the latest
earlier build of the same runner that has such a flight. The Compare tab applies the rule to all flights of a
runner at once, so with no run ticked it can show something else for the same build: when the runner's newest job
holds only runs of this build that cannot be used, while another build flew well in it, Compare shows this build
as not ranked and the Advanced tab takes the build's last job that has a valid flight. And when a build flew from
a save in an older job and started a new game in the newest job, beside another build that flew from a save
there, Compare takes its new-game runs and the Advanced tab its runs from a save.

New runs also keep each reading of the memory (`memory.jsonl` in the run folder: the counter value of the moment,
the game's video memory, the card's memory in use by all programs, the game's RAM and its private memory, in MB,
and how long the reading took). Runs made before that hold only the highest values.

## 7. The presets and the game settings they pin

A preset (a file in `presets\`) states the rendering conditions once and how a runner is put into them: keys for
the runners' `settings.ini`, launch variables, and what the checks expect. Every runner gets the same keys. A key
whose name is not among the strings of the runner's program is left out of its file, and the run says so. A key that
the runner calls unknown in its log, and ignores, is left out of its next runs. The run in which rbench learns that
flew under the same settings as those: it gets the same warning, is judged by the same checks and is ranked with them.
Only when the runner takes that setting as a launch variable instead is that first run invalid, because the next runs
have the setting and it had not. A runner that lacks a setting is still ranked beside one that took it, and Compare
names the setting beside the lead, because it can be one that changes the speed. The prefix of the launch variables is
read from the runner's program, never from the name you gave it.

| Preset | Conditions |
| --- | --- |
| `a` (default on NVIDIA cards) | output 3840x2160; DLSS Super Resolution, Quality (render 2560x1440), model K, sharpening off; frame generation off; Reflex off; the title's frame rate 60; console profile Series X; ray tracing on (the title's own value) |
| `a-taa1` | preset `a`, with the title's temporal anti-aliasing field at 1 in every runner: kept for runs made with it earlier |
| `b` (default on other cards) | output 3840x2160, the title's own upscaler, frame generation off, Reflex off, Series X |

All presets also pin six of the game's own settings at the game's start values for Series X:

| Setting (runner key) | Value |
| --- | --- |
| `gamma` (brightness) | 15 |
| `decoration_resolution_shift` | 0 |
| `grass_lod` | 1 |
| `shadow_alpha_tinted_shadows` | on |
| `vehicle_hd_count` | 2 |
| `manual_mip_bias` | 0 |

A runner writes these values into every settings block the game applies, so a settings file the game loads later
cannot change them. Every other game setting keeps the game's own start value: a run's data folder holds no game
settings file, so the game has nothing else to load.

## 8. The checks

After the analysis, `checks.json` records one entry per check, each with what was expected, what was found, and the
line or number it was found in. A check answers `pass`, `warn`, `fail`, or `unknown` when the run's files do not hold
the evidence. The verdict is **invalid** when any check fails, **valid with warnings** when any warns or answers
`unknown`, and **valid** otherwise. The report adds its own reasons to call a run invalid (an unhealthy capture, no
figures, a failed or aborted run).

| Group | What it checks | Fails when | Warns when |
| --- | --- | --- | --- |
| `run` | every planned measured pass finished; the run's flags; the power source; the game's frames could be seen on a screen at the start and at the end; how full the graphics card's memory was (`run.video_memory`); that the weather stayed as set (`run.weather`) and, where a job asked for one, that the game showed it (`run.weather_asked`, `run.rain`) | no pass finished; the PC ran on battery; the frames could not be seen | some passes missing; a flag (busy PC, runner ended by force, lid opened or closed during the run, ...); 95 % or more of the card's memory in use; the weather changed on the way, or was not the one asked for |
| `conditions` | the runner's log proves the preset: output and render size, upscaler and mode, DLSS model, frame generation, Reflex, frame-rate request and cap, console profile, ray tracing, the settings line, refused settings, data and cache folders, shader replacement, variables | a condition is proven wrong | a mod was loaded, Streamline not in use, a variable the preset does not name |
| `title` | the six pinned settings as the runner put them in; the game's start values are Series X; the game's settings file; the settings profile container; the temporal anti-aliasing field | a pin off its value; another console's start values | the container missing or rewritten; the temporal anti-aliasing field not the game's own value |
| `clean` | per measured pass, inside its window: no pipelines being made, no dropped draws, no hitch line, no exception report | pipelines made, draws dropped or an exception inside a measured pass | a hitch line |
| `camera` | per pass: the camera followed the route within 0.05 m (read-back delay up to 0.5 s) and the right heading; each quarter of the flight and the whole flight lasted the zone's seconds within 1 s | off the route, a quarter or the flight too long or too short, or a mark missing | the same in a warm-lap pass |
| `capture` | how PresentMon ran (`capture.backend`), its exit codes, lost events, and the capture's health | any problem of section 4 | more than one swap chain presented outside the windows; synthetic frames |
| `cap` | per measured pass: the share of frames within 0.5 ms of 16.667 ms | - | more than 5 %: the title's 60 fps limit shaped the pass |
| `runner` | the runner's rights as the setting asks (`runner.integrity`); whether the runner's NVIDIA driver profile was set (`runner.nvprofile`) | - | other rights than asked; the profile not set, or set smaller than the runner wants (apply it in Runners; a line of the runner in words rbench does not know counts as neither) |
| `hook`, `save` | a flight from a save: the verified hook pack hosted the flight (`hook.pack`); the save the run used (`save.kind`). A flight that starts a new game: the run's copy of VIrage's flight file was the file rbench pins (`hook.pack`); the run copied no save (`save.kind`) | the run's copy of the flight file was not the pinned file | no recorded save hash; a fake run, which stages no hook pack and no flight file |
| `hook.boot`, `hook.no_capture`, `save.none` (only a flight that starts a new game) | rbench's proxy loaded the run's flight file, the file started by itself, and its lines in the runner's log show that the game was changed in the usual order; nothing recorded or counted inside the game; no save in the run's data folder | the flight file said that it cannot change this game; a variable, a line of the file or a file in the run folder shows that something recorded or counted inside the game; a save was in the data folder before the start | a save is in the data folder after the run |

`evidence.unknown` lists the checks that answered `unknown`. One is `unknown` by design: with preset `b` no runner
logs its render size. A condition that no runner's log could prove (the ultrawide module, the window mode) has no
check.

What VIrage's flight file must say while it starts is a table for each version of the file that rbench has pinned.
A line of the file that is missing from the log leaves `hook.boot` `unknown` and never fails it: lines get lost,
and the flight's own events prove the flight. A run flown by a version that this rbench has no table for is
`unknown` in `hook.boot` and `hook.no_capture`. A flight from a save gets none of the three checks of a new game.

## 9. Comparing runs

1. **The unit is a runner build.** Runs of one build are repeats: they are combined and never ranked against each
   other. Two builds of one runner are two entries and are ranked against each other.
2. **The metric is the mean of zones.** The pooled frame rate is shown as information and never decides.
3. **A build's figure is the median of its valid repeats.** Invalid repeats are left out unless "Include invalid
   runs" is ticked; a repeat whose blocking conditions differ from its build's other repeats is left out with the
   field named. The repeats that stay are the largest set that agrees; of several equally large ones, the one with
   the repeat flown first. The same median is taken for the median frame time, the 1 % low and each zone.
4. **Repeat spread** = 100 x (largest - smallest) / median of the valid repeats' mean of zones (and the same for the
   median frame time); unknown with one valid repeat.
5. **A lead** between the first and the second build is called when the first's mean of zones is ahead by at least
   the noise, margin = 100 x (fps1 - fps2) / fps2, **and** the second's median frame time is longer by at least the
   noise, 100 x (p50_2 - p50_1) / p50_1. The noise is the larger of 3 % and the repeat spreads of the two builds,
   separately for the mean and the median. Identical runs differ by a few percent in a zone's mean, and a single long
   freeze moves a zone's mean by several percent but its median not at all. A build whose repeats spread more than
   3 % gets a warning. Per-zone leads use the same rule on the zone figures.
6. **Who is ranked together.** Every condition a run was made under is a field of one of three classes:
   - **blocking**: route (fingerprint), zones, preset (with it, whether the job asked for NVIDIA's Streamline layer at
     every start), the title's temporal anti-aliasing field, save (the save's hash, or "none (new game)"), settings
     profile container, hook (`shvi`, `vise`, or VIrage's flight file with its version and the hash of the run's
     copy), graphics card, graphics driver, display mode, power, lid, what is drawn over the picture, frame source, the
     weather (which one, kept or changed on the way, and for rain whether the drops could be switched on), and for
     timed runs whether the frame rate counts generated pictures, where the game's log says it;
     and the game's settings in force when both runs prove them and they differ. Builds are ranked together only when
     they agree in all of them; the largest such group is ranked when it is the only largest one, and the others are
     listed "not ranked" with the fields in which they differ from it. (The fingerprint covers the zones and the warm
     lap: where only those differ, they are named and not the route.) When several groups are the largest, nobody is
     ranked. The order in which the runs were chosen does not decide who is ranked together.
   - **caveat**: warm state, hook build, plugin build, runner rights, rbench's version, the preset's settings that one
     runner does not know, and the game's settings in force when one run cannot prove them. A caveat never stops a
     ranking; it is named beside the lead.
   - **information**: the runner build, the save kind, whether the graphics vendor is verified. Only shown.

   A field recorded in some runs and missing in older ones is a caveat ("not recorded"), never a block. One
   exception: a run that started a new game is kept apart from a run that records no save, because that run flew
   from a save.

   A missing value is no bridge either. Among the builds that are ranked, every blocking field has at most one
   recorded value, and so have the game's settings in force where they are proven. An old run that does not record
   the weather is ranked with builds that agree with each other, with the caveat beside the lead; it never brings a
   flight in kept weather and one in changed weather into one ranking. Such a run can fit more than one group. When
   that leaves several largest groups, nobody is ranked. The reason then names the builds that fit more than one
   group, or says how many they are when there are more than three. The repeats of a build follow the same rule, here
   and where the Advanced tab takes a build as the base.

   A flight that starts a new game is never ranked with a flight from a save: its save is "none (new game)", its hook
   is the flight file, and its route fingerprint is of another kind, which also covers the flight file that flew. Two
   flights that start a new game are ranked together only when the same flight file flew them, so every version of
   that file is a group of its own. An older rbench reads the save and the hook of such a run as not recorded. It
   keeps the run apart by its fingerprint, as long as every other build in the comparison records a fingerprint too.
   Compare runs that started a new game with this version of rbench or a later one.

   A **timed run** (the Run tab's card "Timed run", or `rbench-cli timed`) has no route: rbench records a game that
   is already running for a fixed time while it is played by hand, with the same capture and the same figures, and
   writes the start and end marks itself. Its route key is the scene's name and the seconds, so timed runs of one
   scene and length are shown together and never with a flight. Its game settings count as not proven, because
   rbench neither sets nor checks them, and a valid verdict says only that the recording is whole (the seconds
   asked for, the program running and in front, no frame longer than 8 seconds, a healthy capture).

   A timed run counts every picture that reaches the screen, and generated pictures are among them when frame
   generation is on. rbench cannot see that from outside. Of a game that its own Play started it has the runner's
   console output and reads there, for the time of the recording, whether frame generation was on and how many pictures
   were shown for each one the game drew (`timed.game_log` in `run.json`, check `timed.frame_generation`, which
   warns). Where the log says nothing, or the game was started another way, the run says nothing either: not known is
   never taken for off.

   A timed run can be started "to the PortWatch Lab's testing standard": the player names the upscaler and says
   they keep the Lab's rule, which the run records as said, not as checked. Checks are added for the picture's size
   (3840x2160 in the game's log, or else the desktop's), for the size DLSS drew it at (2560x1440, only where the log
   says it) and for a recording the Lab reads as a frame-time log; all of them only warn. A recording whose log goes
   against the rule is not offered as a report, and none is started while the log says frame generation is on. The
   run's page offers the numbers the Lab's form asks for, worked out with the Lab's published formulas, and the
   measured frames as a log file.
   rbench sends nothing: the player files the report.

## 10. Differences that no setting removes

Each of these makes runs differ in a way that rbench can only record. Where rbench can see the difference in a run's
files, it is a field of the comparison's conditions.

- **Presentation.** When the output size differs from the screen's, runners may present differently: some present
  the full output and let the desktop compositor scale it, others present at the screen's size; on a laptop the
  picture may also be copied to the adapter that drives the panel. The report shows the present modes. Only a screen
  of the output's size on the graphics card that renders removes this.
- **Frame cap.** The runners hold every frame to the title's interval and cannot exceed 60 fps. The `cap` check and
  the comparison catch zones where a cap shaped the result.
- **Runner rights.** Runners started with standard rights do not write NVIDIA's shader-heap driver profile; "Apply
  NVIDIA profile" (Runners) lets them. The check `runner.nvprofile` and the field "runner rights" show how a run was.
- **The laptop's lid.** A closed laptop cools differently from an open one; the lid is a blocking field.
- **What the runners are**: their shader and pipeline handling, ray-tracing structure builds, texture streaming and
  memory budgets differ. That is what the benchmark measures.
