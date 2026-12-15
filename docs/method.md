# How rbench measures

This describes what rbench does in a run and why, so that its figures can be judged without reading the code.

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

Each zone is flown as one pass. A pass moves the player to the zone's start, waits 14 seconds while the world
loads around it (the warm-up), then flies a script camera along the zone's path at a fixed speed with a 50 degree
field of view. The clock is set to 12:00 at the start of the pass and to 22:00 at the half-way point, so every zone
is seen by day and by night; the weather is set to sunny. The camera's position depends on the time since the
flight began, not on the number of frames, so a slow runner shows the same places at the same moments as a fast
one, with fewer pictures.

The route comes from VIrage, an open benchmark for this game (MIT licence, commit
`67c564ae59797324b91905f79396ffd505b72144`), as Kelvaroq ships it. `routes\virage-reference.route.json` holds its
zone settings and way-points unchanged, plus a model of the camera's path and the tolerances that rbench uses to
check each flight. [NOTICE.md](../NOTICE.md) has the licence.

The flight is made by the plugin `benchmark_flyover.asi`, a script for the game hosted by the script hook
`shvi_core.dll` (ScriptHook VI core). Both ship with Kelvaroq; rbench copies them from the Kelvaroq installation
during `setup` and does not include them. The plugin reads its settings from `BENCHMARK_*` environment variables
and writes two kinds of file into the run folder:

- `scenario.jsonl`, one line per event, each with the value of Windows' high-resolution counter
  (QueryPerformanceCounter, the same clock PresentMon uses): `anchor` when the game is in the world, then for each
  pass `pass`, `setup`, `phase warmup`, `phase flight`, `checkpoint quarter`, `checkpoint half`,
  `checkpoint three_quarters`, `finish flyover`, and at the end `finish session`;
- `p<n>-flight-camera.csv`, the camera's position about once a second during the flight of pass n.

## 2. How the flight gets into each runner

**Kelvaroq** starts the hook in its own engine and flies the route with its built-in benchmark. rbench runs
`kelvaroq-cli bench 1 --zones ... --console series-x --set key=value ... --shots off --json`, follows its output,
and then copies Kelvaroq's run folder into `<run>\kelvaroq\`. A command with `--set` makes Kelvaroq play a short job
of games: a reference game opens it and another closes it, with an unmeasured throwaway game first when Kelvaroq's
own counter asks for one. rbench imports the first complete reference that shows every asked value, and records
which one and why. `--shots off` stops Kelvaroq from taking its screen captures, which it would otherwise read back
from the graphics card inside the measured windows.

**The source runners** do not start the hook themselves. rbench puts its own small `xinput1_4.dll` (the "proxy",
C source in `proxy\`) beside a private copy of the runner's exe. The runner loads that DLL at start, as it loads the
system's game-controller library. When the environment says `RBENCH_PROXY=1` and the command line contains `run`
and `--execute`, the proxy loads `shvi_core.dll` from the run folder and calls its documented start function; the
hook then finds the game in the runner's process and loads the plugin. Without `RBENCH_PROXY=1` the proxy only
passes controller calls on to Windows. This way is called the provider `shvi`. A second way, `vise`, loads the same
plugin through the VISE runtime; it is less proven and used only when asked for.

The game stops at a screen that waits for a button before it loads the save. From 15 seconds after the start,
rbench presses accept every 5 seconds until the plugin reports `anchor`. During the flight it nudges the camera
stick left and right every 25 seconds, because the game switches to a cinematic idle camera after about 80 seconds
without input; the scripted camera ignores the nudge. The presses go through the proxy's virtual controller
(`--input keys`, the default: rbench appends lines to `keys.txt`, which the proxy follows) or through the runner's
own scripted-input file (`--input script`: all presses written in advance).

Each source-runner run gets:

- a fresh data folder: the benchmark save that ships with Kelvaroq and the game's settings profile container copied
  from a played data folder, so that the game does not show its first-run setup screens and every runner starts
  with the same profile;
- `settings.ini` written from the preset;
- an environment built from scratch for the runner's own variables: every inherited variable of the runners, the
  plugin, VISE and rbench is removed first, then the data folder, the runner's normal shader cache, the host's
  shader-replace, DLSS and Streamline folders, the preset's variables (such as the output size and the DLSS model),
  the plugin's `BENCHMARK_*` block and the proxy's variables are set. `bench.py run <runner> --dry-run` prints the
  command line and every variable.

The runner is started as `<host>\<exe> run <game exe> --execute --console series-x`. Its standard output goes to
`runner.log`. rbench follows `runner.log`, the hook's log and `scenario.jsonl`, enforces a deadline for every step,
and stops the run as soon as another runner or Kelvaroq's engine is started on the PC. After the last flight it
posts a close message to the runner's window and ends the runner by force only if it does not close within 20
seconds.

## 3. What PresentMon records

Every frame is taken from Intel PresentMon 2.6.1, the same for all four runners. rbench starts it before the runner:

```
PresentMon-2.6.1-x64.exe --process_name <runner exe> --output_file <run>\presentmon-frames.csv
                         --v1_metrics --qpc_time --no_console_stats --session_name bench_pm_frames
```

PresentMon writes one row per call of the DXGI `Present` function by any process with that exe name (for Kelvaroq:
`kelvaroq-engine.exe`). The columns used are the process id, the swap chain, `QPCTime` (the counter value at the start
of the `Present` call, the same clock as the plugin's events), `msBetweenPresents`, `Dropped`, `PresentMode`,
`AllowsTearing`, `msInPresentAPI` and `msGPUActive`. Before the stop command rbench reads the trace session's own
counters of lost events and buffers, because PresentMon does not report them when it is stopped from outside.

From the file rbench keeps the rows of the runner's process, and of those the swap chain with the most presents.
The capture is healthy when PresentMon and its stop command ended with code 0, nothing was lost, the file has the
exact header, the time stamps rise strictly and agree with `msBetweenPresents`, the rows are from the runner's exe,
the capture began before the first flight and ended after the last, no other swap chain presented inside a measured
window, and every measured window holds frame times. An unhealthy capture makes the run INVALID.

For Kelvaroq the engine's own record of its presents (`kelvaroq\presents.csv`) is a cross-check: the report pairs
PresentMon's presents with the engine's inside each window and shows how well they agree.

The game's frames must be shown on a screen. On 2026-12-15 two vodka runs with the laptop's lid closed and no other
screen flew zone 1 to the end while the runner logged 40 to 47 frames a second, yet PresentMon (exit code 0, no event
lost) wrote no file, and two more PresentMon sessions (one for all processes, one for vodka.exe) recorded nothing
either, not even the desktop compositor. That no frame shown means nothing recorded is inferred from those runs, not
yet proven with the lid open. rbench therefore reads the lid, the console display and the active displays
(`winutil.display_state()`) before a run and at its end: a real run is refused when the lid is closed and no other
screen is active, or the display is off, and `run.json` records the state (`display_state`) at the start and at the
end. When such a run has no capture file, the analysis says why: the lid was closed and no other screen was active,
so no frame was shown.

## 4. Cutting frames into zones

A pass's measured window runs from its `phase flight` event to its `finish flyover` event, both included. Its
frames are the presents whose counter value lies in the window, in time order. The frame time of a present is the
time since the previous present in the same window; the first present of a window has none, so the interval that
straddles the start is thrown away.

A pass counts only when all eight of its events (`pass`, `setup`, `phase warmup`, `phase flight`, the three
checkpoints, `finish flyover`) are in the file in the plugin's order and their time stamps do not go backwards. The
supervisor stops a run whose events leave that order, and the analysis gives such a pass no figures.

With `--warm` every chosen zone is flown twice in one session; the first lap lets the runner prepare what the route
needs and is not measured. For Kelvaroq, whose `--set` jobs refuse `--warm`, an earlier game of the same job stands
in for the warm lap; the comparison treats that as a different condition.

## 5. The figures

The figures are Kelvaroq's own definitions, reproduced exactly: applied to Kelvaroq's own frame file, rbench's code
gives Kelvaroq's own results to the last digit (a test checks this against both of Kelvaroq's built-in runs on this
PC). For one window, with n frame times sorted in ascending order:

| Figure | Definition |
| --- | --- |
| Samples | n, the presents in the window minus one |
| FPS (`fps_mean`) | 1000 x n / (sum of the frame times in ms): frames divided by the time they took |
| p50, p95, p99, p99.9 (ms) | nearest rank, no interpolation: the value at position ceil(p x n) in the sorted list |
| 1% low (`low_1pct_fps`) | 1000 x k / (sum of the k longest frame times), k = ceil(n x 0.01): the frame rate over the slowest 1 % |
| 0.1% low (`low_0_1pct_fps`) | the same with k = ceil(n x 0.001) |
| Over 100 ms | the number of frame times above 100 ms |
| Worst (ms) | the longest frame time |
| Displayed FPS | all presents in the window divided by the window's length |

"All zones (pooled)" applies the same formulas to the frame times of all measured zones together, so a long zone
weighs more. "Mean of the zones" is the plain average of the zones' FPS, each zone the same weight.

The report also shows, per zone and only as information: the share of presents PresentMon flagged as not displayed,
the present modes, whether tearing was allowed, the share of frame times within 0.5 ms of 16.667 ms (the title's 60
fps interval), and the median time on the graphics card and inside the `Present` call.

## 6. The presets and the game settings they pin

A preset (a file in `presets\`) states the rendering conditions once and how each runner is put into them: keys for
the source runners' `settings.ini`, launch variables, the `--set` values for Kelvaroq, and what the checks expect.

| Preset | Conditions |
| --- | --- |
| `a` (default) | output 3840x2160; DLSS Super Resolution, Quality (render 2560x1440), model K, sharpening off; frame generation off; Reflex off; the title's frame rate 60; console profile Series X; ray tracing on (the title's own value). The only configuration in which all four runners write their render size into their log. |
| `a-taa1` | preset `a`, with the title's temporal anti-aliasing field at 1 in all four runners (see section 8) |
| `b` | Kelvaroq's built-in standard: output 3840x2160, the title's own upscaler, frame generation off, Reflex off, Series X. The source runners cannot run above 60 fps; Kelvaroq runs without a cap. A second figure beside `a`, not the headline comparison. |
| `settings-probe` | for one experiment only (docs/first-runs.md); not for comparing runners |

Presets `a`, `a-taa1` and `b` also pin six of the game's own settings at the game's start values for Series X:

| Setting (runner key) | Value |
| --- | --- |
| `gamma` (brightness) | 15 |
| `decoration_resolution_shift` | 0 |
| `grass_lod` | 1 |
| `shadow_alpha_tinted_shadows` | on |
| `vehicle_hd_count` | 2 |
| `manual_mip_bias` | 0 |

The source runners get them in `settings.ini`, Kelvaroq as `--set` values. A runner writes these values into every
settings block the game applies. They are pinned because Kelvaroq's launcher puts its profile's settings file into
every Kelvaroq run, and that file holds the game's Series S values for five of them. Every other game setting keeps
the game's own start value: a source runner's data folder holds no game settings file, so the game has nothing else
to load.

## 7. The checks

After the analysis, `checks.json` records one entry per check, each with what was expected, what was found and the
line or number it was found in. A check answers `pass`, `warn`, `fail`, or `unknown` when the run's files do not hold
the evidence. The verdict is INVALID when any check fails, VALID, WITH WARNINGS when any warns or answers `unknown`,
and VALID otherwise. The report adds its own reasons to call a run INVALID (an unhealthy capture, no figures, a
failed or aborted run).

| Group | What it checks | Fails when | Warns when |
| --- | --- | --- | --- |
| `run` | every planned measured pass finished; the harness's flags; the power source; the game's frames could be seen on a screen at the start and at the end (`run.display`); for Kelvaroq, Kelvaroq's own verdict on the imported game | no pass finished; the PC ran on battery; the frames could not be seen at the start or the end (lid closed with no other screen, or the display off); Kelvaroq did not accept the game itself | some passes missing; any flag (busy PC, runner ended by force, Kelvaroq's panel shown, Kelvaroq game after an earlier one, lid opened or closed during the run ...); the lid closed with an external screen, or with screens that could not be read |
| `conditions` | the runner's log proves the preset: output and render size, upscaler and mode, DLSS model, frame generation off, Reflex, frame-rate request and cap, console profile, ray tracing, the settings line, refused settings, data and cache folders, shader replacement, variables; for Kelvaroq, its imported files | a condition is proven wrong | a mod was loaded, Streamline not in use, a variable the preset does not name |
| `title` | the six pins as the runner put them in; the game's start values are Series X; the game's settings file; for Kelvaroq, whether that file could change anything; the settings profile container; the temporal anti-aliasing field | a pin off its value; another console's start values; a settings file with an unpinned value off Series X | the container missing, not rbench's copy or rewritten; the temporal anti-aliasing field not the game's own value |
| `clean` | per measured pass, inside its window: no pipelines being made, no dropped draws, no hitch line, no exception report | pipelines made or draws dropped or an exception inside a measured pass | a hitch line |
| `camera` | per pass: the camera followed the route within 0.05 m (read-back delay up to 0.5 s) and the right heading; each quarter of the flight and the whole flight lasted the zone's seconds within 1 s | off the route, or a quarter or the flight too long or too short, or a mark missing | the same in a warm-lap pass |
| `capture` | PresentMon's exit codes, lost events, and the capture's health | any problem of section 3 | more than one swap chain presented outside the windows |
| `cap` | per measured pass: the share of frames within 0.5 ms of 16.667 ms | - | more than 5 %: the title's 60 fps limit shaped the pass |

`evidence.unknown` lists the checks that answered `unknown`. Some are `unknown` by design: with preset `b` no runner
logs its render size, and Kelvaroq's DLSS model is not in its log. `run.display` is `unknown` for runs made before
rbench recorded the display state, and for a laptop whose lid was read at one end of the run but not at the other:
Windows reports the display on even with the lid closed, so the display alone does not show that the frames could
be seen. Such a run is still compared as a run with the lid it reported, so that one failed reading does not set it
apart from its equals.

## 8. Differences that no setting removes

Each of these makes runs differ in a way that rbench can only record. Where rbench can see the difference in a run's
files, it is a field of the comparison's conditions and runs that differ in it are not ranked against each other.

- **Presentation on a laptop.** At a 3840x2160 output on a 2560x1600 panel, vodka and Kovak present a 3840x2160
  picture that the desktop compositor scales; yotikz and Kelvaroq present at the panel's size. The final scale, the
  copy to the integrated adapter that drives the panel and the present mode differ. The comparison shows the present
  modes. Only an external 3840x2160 display on the discrete card removes this.
- **Frame cap.** The source runners hold every frame to the title's interval and cannot exceed 60 fps; how Kelvaroq
  enforces its cap is not visible. In preset `b` Kelvaroq has no cap. The `cap` check and the comparison catch zones
  where a cap shaped the result.
- **DLSS model in Kelvaroq** cannot be set from its command line; by its engine's own text it is K at Quality.
- **Kelvaroq's own additions on the DLSS path** (continuous history, a mask, a lighting filter) and **Streamline**,
  through which the source runners present even with frame generation off.
- **The title's temporal anti-aliasing field.** Kelvaroq's engine gives it 1 where the game asks for its own value
  2, which the source runners keep under presets `a` and `b`. What 1 changes is not known. The check
  `title.temporal_aa` records the value of each run, and the comparison does not rank runs with different values.
  Preset `a-taa1` sets 1 in all four runners.
- **Kelvaroq's performance panel.** Unless Kelvaroq's "Pure measure (no performance panel)" setting is on, Kelvaroq
  draws its panel over the measured pictures. A run that shows it is not ranked against the source runners.
- **Kelvaroq's settings file.** Kelvaroq's launcher puts its profile's settings file (written on Series S) into every
  run. Whether the game applies such a file after its first settings apply is not known yet; until the experiment
  in docs/first-runs.md has answered, a Kelvaroq run's game settings are not proven and it is not ranked against
  the source runners.
- **An earlier game in Kelvaroq's job.** When the imported game followed an earlier game of the same job (a throwaway
  game), it was not flown cold as the source runners' first session is; the comparison treats it as a different
  condition.
- **The laptop's lid.** A closed laptop cools differently from an open one, which changes how long the graphics
  card and the processor hold their clocks. A run whose frames could not be seen is refused or invalid anyway; with
  an external screen a closed lid is allowed, but the lid is a field of the comparison's conditions, so runs made
  with the lid open and closed are not ranked against each other, and a lid opened or closed during a run is a
  warning.
- **How the hook is started**: by Kelvaroq's engine, or by rbench's proxy in the source runners.
- **What the runners are**: their ray-tracing structure builds, texture streaming and memory budgets, shader
  replacement sets and queues differ. That is what the benchmark measures.
